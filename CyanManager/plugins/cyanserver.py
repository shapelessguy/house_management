"""Hardware monitor plugin: cyanserver's CPU, memory, disks (space, reads and writes) and
network, over one SSH connection kept open.

The connection is the system's ssh (its keys, ~/.ssh/config, known_hosts), with a shell left
running on the server: each fetch() sends it one command, and reads the answer, from /proc.
If the connection drops (the server rebooting, the network), fetch() raises, and the next
ones connect again, at most every RETRY seconds.

Needs: logging in to the server without a password (a key, `ssh-copy-id claudio@cyanserver`;
with a FIDO key, a touch when it connects, within LOGIN seconds), the server's host key known
(`ssh claudio@cyanserver` once, answering yes).

Add it to the Hardware Monitor's "Plugins": plugins/cyanserver.py.
"""
import os
import queue
import re
import subprocess
import threading
import time

HOST = "claudio@cyanserver"
MACHINE = "cyanserver"
ANSWER = 5.0        # seconds an answer may take before the connection counts as dropped
LOGIN = 15.0        # seconds connecting and logging in may take (a name looked up, a busy server)
RETRY = 5.0         # seconds between attempts to connect again
END = "__cyanmanager_end__"

SSH = ["ssh", "-T",
       "-o", "BatchMode=yes",              # never a prompt: nobody is there to answer it
       "-o", "ConnectTimeout=10",
       "-o", "ServerAliveInterval=5",      # a dead link noticed in ~15 s even when idle
       "-o", "ServerAliveCountMax=3",
       # a connection of its own: ~/.ssh/config shares one (ControlMaster), and this one,
       # kept open for good, would leave the server open to every other ssh without a login
       "-o", "ControlMaster=no",
       "-o", "ControlPath=none",
       HOST, "sh"]

# no askpass window: with a FIDO key ssh opens one ("Confirm user presence") at each attempt,
# and the attempts, every RETRY seconds while nobody touches the key, would pile them up;
# the key blinking is the only sign that it waits for a touch
ENV = dict(os.environ, SSH_ASKPASS="", SSH_ASKPASS_REQUIRE="never")

# what the server's shell runs at each fetch(), each part after its @name: the CPUs' time
# counters, memory, load, the network's byte counters (and which interfaces are hardware),
# the disks' sector counters, the filesystems' space
READ = ("echo @stat; grep '^cpu' /proc/stat; "
        "echo @mem; grep -E '^(MemTotal|MemAvailable|SwapTotal|SwapFree):' /proc/meminfo; "
        "echo @load; cat /proc/loadavg; "
        "echo @net; tail -n +3 /proc/net/dev; "
        "echo @hardware; ls -d /sys/class/net/*/device; "
        "echo @disk; cat /proc/diskstats; "
        "echo @space; df -B1 -P -x tmpfs -x devtmpfs -x overlay -x squashfs -x efivarfs | tail -n +2")

# interfaces that are not a link of the server's own (Docker's, containers', bridges)
VIRTUAL = re.compile(r"^(lo|veth|docker|br-|virbr|vnet|cni|flannel|tap)")
# whole disks, not partitions or loop devices: sda, vdb, nvme0n1, mmcblk0
DISK = re.compile(r"^(sd[a-z]+|vd[a-z]+|xvd[a-z]+|hd[a-z]+|nvme\d+n\d+|mmcblk\d+)$")


class Link:
    """The ssh process and the shell on the server, kept running between fetch()es."""

    def __init__(self):
        self.proc = subprocess.Popen(
            SSH, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1,
            env=ENV, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))     # no console window on Windows
        self.lines: queue.Queue = queue.Queue()
        self.errors: list[str] = []
        threading.Thread(target=self._pump, args=(self.proc.stdout, self.lines.put), daemon=True).start()
        threading.Thread(target=self._pump, args=(self.proc.stderr, self._error), daemon=True).start()

    @staticmethod
    def _pump(stream, put):
        for line in stream:
            put(line.rstrip("\n"))
        put(None)                       # the stream closed: ssh ended

    def _error(self, line):
        if line:
            self.errors = (self.errors + [line])[-3:]

    def why(self) -> str:
        return " / ".join(self.errors) or (f"ssh ended ({self.proc.returncode})" if self.proc.poll() is not None
                                           else "no answer")

    def ask(self, command: str, wait: float = ANSWER) -> list[str]:
        """The command's output lines; ConnectionError if the connection is gone."""
        if self.proc.poll() is not None:
            raise ConnectionError(self.why())
        try:
            self.proc.stdin.write(f"{command}; echo {END}\n")
            self.proc.stdin.flush()
        except OSError:
            raise ConnectionError(self.why()) from None
        out, end = [], time.monotonic() + wait
        while True:
            try:
                line = self.lines.get(timeout=max(0.0, end - time.monotonic()))
            except queue.Empty:
                raise ConnectionError(f"no answer in {wait:.0f} s") from None
            if line is None:
                self.proc.wait(5)
                raise ConnectionError(self.why())
            if line == END:
                return out
            out.append(line)

    def close(self):
        if self.proc.poll() is None:
            self.proc.kill()
            self.proc.wait(5)


link = None
tried = 0.0         # when it last tried to connect
before = {}         # each CPU's (busy, total) time, each counter, at the last reading


def _connect():
    global link, tried, before
    wait = RETRY - (time.monotonic() - tried)
    if wait > 0:
        raise ConnectionError(f"not connected, trying again in {wait:.0f} s")
    tried = time.monotonic()
    link, before = Link(), {}
    try:
        link.ask("true", LOGIN)         # logged in, the shell answers
    except ConnectionError:
        link.close()
        link = None
        raise


def fetch():
    global link
    if link is None:
        _connect()
    try:
        lines = link.ask(READ)
    except ConnectionError:
        link.close()
        link = None
        raise
    return {MACHINE: _sensors(lines)}


def _rate(key, count, now):
    """Bytes a second since the last reading (None the first time, or if the counter restarted)."""
    last = before.get(key)
    before[key] = (count, now)
    if last is None or count < last[0] or now <= last[1]:
        return None
    return (count - last[0]) / (now - last[1])


def _sensors(lines):
    now = time.monotonic()
    parts, part = {}, None
    for line in lines:
        if line.startswith("@"):
            part = parts.setdefault(line[1:], [])
        elif part is not None:
            part.append(line)
    out = []

    def add(id, group, name, unit, value):
        if value is not None:
            out.append({"id": id, "group": group, "name": name, "unit": unit, "value": value})

    # CPU: the share of time not idle since the last reading
    for line in parts.get("stat", []):
        f = line.split()
        t = [int(x) for x in f[1:9]]                # user nice system idle iowait irq softirq steal
        total, busy = sum(t), sum(t) - t[3] - t[4]
        last = before.get(f[0])
        before[f[0]] = (busy, total)
        if last is None or total == last[1]:
            continue                                # the CPU's usage: from the next reading
        load = 100.0 * (busy - last[0]) / (total - last[1])
        if f[0] == "cpu":
            out.insert(0, {"id": "cpu:load", "group": "CPU", "name": "CPU usage", "unit": "%", "value": load})
        else:
            n = int(f[0][3:])
            add(f"cpu:load:{n}", "CPU", f"CPU{n + 1} usage", "%", load)
    for line in parts.get("load", []):              # 0.52 0.58 0.59 1/389 12345
        add("cpu:loadavg", "CPU", "Load average (1 min)", "", float(line.split()[0]))

    mem = {}
    for line in parts.get("mem", []):
        key, value = line.split(":", 1)
        mem[key] = int(value.split()[0]) * 1024
    if mem.get("MemTotal"):
        used = mem["MemTotal"] - mem.get("MemAvailable", 0)
        add("mem:load", "Memory", "Memory usage", "%", 100.0 * used / mem["MemTotal"])
        add("mem:used", "Memory", "Memory used", "B", used)
    if mem.get("SwapTotal"):
        add("mem:swap", "Memory", "Swap used", "B", mem["SwapTotal"] - mem.get("SwapFree", 0))

    # network: each of the server's own interfaces; the total, of the hardware ones only (a
    # VPN's bytes go through one of them too)
    hardware = {line.split("/")[4] for line in parts.get("hardware", []) if line.count("/") >= 5}
    down = up = 0.0
    counted = False
    for line in parts.get("net", []):
        name, _, counters = line.partition(":")
        name, f = name.strip(), counters.split()
        if VIRTUAL.match(name) or len(f) < 9:
            continue
        rx, tx = _rate(f"net:{name}:rx", int(f[0]), now), _rate(f"net:{name}:tx", int(f[8]), now)
        add(f"net:{name}:down", "Network", f"{name} download", "B/s", rx)
        add(f"net:{name}:up", "Network", f"{name} upload", "B/s", tx)
        if name in hardware and rx is not None and tx is not None:
            down, up, counted = down + rx, up + tx, True
    if counted:
        out[len(out):] = [{"id": "net:down", "group": "Network", "name": "Download", "unit": "B/s", "value": down},
                          {"id": "net:up", "group": "Network", "name": "Upload", "unit": "B/s", "value": up}]

    # disks: reads and writes of each whole disk (sectors of 512 bytes), and of them all
    reads = writes = 0.0
    counted = False
    for line in parts.get("disk", []):
        f = line.split()
        if len(f) < 10 or not DISK.match(f[2]):
            continue
        r, w = _rate(f"disk:{f[2]}:r", int(f[5]) * 512, now), _rate(f"disk:{f[2]}:w", int(f[9]) * 512, now)
        add(f"disk:{f[2]}:read", "Disk", f"{f[2]} read", "B/s", r)
        add(f"disk:{f[2]}:write", "Disk", f"{f[2]} write", "B/s", w)
        if r is not None and w is not None:
            reads, writes, counted = reads + r, writes + w, True
    if counted:
        add("disk:read", "Disk", "Disk read", "B/s", reads)
        add("disk:write", "Disk", "Disk write", "B/s", writes)

    # space: each filesystem on a disk (/dev/...): /dev/sdb2 8001545039872 3257925169152 4743619870720 41% /mnt/earth
    for line in parts.get("space", []):
        f = line.split(None, 5)
        if len(f) < 6 or not f[0].startswith("/dev/"):
            continue
        size, used, free, mount = int(f[1]), int(f[2]), int(f[3]), f[5]
        add(f"fs:{mount}:usage", "Disk", f"{mount} usage", "%", 100.0 * used / (used + free) if used + free else 0.0)
        add(f"fs:{mount}:used", "Disk", f"{mount} used", "B", used)
        add(f"fs:{mount}:free", "Disk", f"{mount} free", "B", free)
        add(f"fs:{mount}:size", "Disk", f"{mount} size", "B", size)
    return out


def close():
    """CyanManager stopping: the connection with it."""
    global link
    if link is not None:
        link.close()
        link = None
