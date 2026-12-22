import { useRef, useState } from "react";
import { api, useAvatars } from "./api";
import { ConfirmDialog } from "./ConfirmDialog";
import { useT } from "./i18n";
import { Icon } from "./panels/icons";

/** A user's round picture: theirs (api/main.py's /api/avatar), or their
 *  initials on a colour of their own -- "cian_cl" is CC, "claudio" C. */

export function initials(name: string): string {
  const parts = name.split(/[_\-.\s]+/).filter(Boolean);
  return (parts.length > 1 ? parts[0][0] + parts[1][0] : (parts[0] ?? "?")[0]).toUpperCase();
}

/** The same colour for a name every time. */
export function hue(name: string): number {
  let h = 0;
  for (const c of name) h = (h * 31 + c.charCodeAt(0)) % 360;
  return h;
}

/** `url`: their picture, or null for the initials; left out, it is looked
 *  up by name (everyone's pictures, api.ts's useAvatars). */
export function Avatar({ name, url: given, size = 36 }: { name: string; url?: string | null; size?: number }) {
  const all = useAvatars();
  const url = given === undefined ? all[name] : given;
  const [broken, setBroken] = useState<string | null>(null);
  const style = { width: size, height: size, fontSize: size * 0.4 };
  if (url && broken !== url) {
    return <img className="avatar" src={url} alt={name} style={style} onError={() => setBroken(url)} />;
  }
  return (
    <span className="avatar avatar-initials" aria-label={name} role="img"
          style={{ ...style, background: `hsl(${hue(name)} 45% 38%)` }}>
      <span className="avatar-letters">{initials(name)}</span>
    </span>
  );
}

/** A small picture and the name beside it, wherever other people are listed. */
export function UserName({ name, size = 24, className = "" }: { name: string; size?: number; className?: string }) {
  return (
    <span className={"user-name " + className} title={name}>
      <Avatar name={name} size={size} />
      <span className="user-name-text">{name}</span>
    </span>
  );
}

const SIDE = 256;

/** The picked file as a small square (its middle), base64: what the server keeps. */
function squared(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const src = URL.createObjectURL(file);
    const img = new Image();
    img.onload = () => {
      const side = Math.min(img.naturalWidth, img.naturalHeight);
      const canvas = document.createElement("canvas");
      canvas.width = canvas.height = SIDE;
      canvas.getContext("2d")!.drawImage(img, (img.naturalWidth - side) / 2, (img.naturalHeight - side) / 2,
                                         side, side, 0, 0, SIDE, SIDE);
      URL.revokeObjectURL(src);
      resolve(canvas.toDataURL("image/jpeg", 0.88));
    };
    img.onerror = () => { URL.revokeObjectURL(src); reject(new Error("not a picture")); };
    img.src = src;
  });
}

/** A user's picture, large, that can be changed (a file from the device) or
 *  taken back to the initials: by the user, in Settings, or by an admin, on
 *  the user's admin page. `onChange` gets the new URL. */
export function AvatarEditor({ name, url, onChange, size = 88 }: {
  name: string; url: string | null | undefined; onChange: (url: string | null) => void; size?: number;
}) {
  const { t } = useT();
  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // Removing asks first: the link is small and easy to hit by mistake.
  const [askRemove, setAskRemove] = useState(false);
  const save = async (image: string | null) => {
    setBusy(true);
    setError("");
    try {
      onChange((await api.setAvatar(name, image)).avatar);
    } catch (e) {
      setError(String(e).replace(/^Error:\s*/, ""));
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="avatar-editor">
      <button type="button" className="ghost avatar-editor-pic" disabled={busy}
              title={t("avatar_change")} aria-label={t("avatar_change")} onClick={() => input.current?.click()}>
        <Avatar name={name} url={url} size={size} />
        <span className="avatar-editor-badge"><Icon name="edit" size={14} className="" /></span>
      </button>
      <input ref={input} type="file" accept="image/*" hidden onChange={async (e) => {
        const file = e.target.files?.[0];
        e.target.value = "";
        if (!file) return;
        try { await save(await squared(file)); } catch (err) { setError(String(err).replace(/^Error:\s*/, "")); }
      }} />
      <b className="avatar-editor-name">{name}</b>
      {url && (
        <button type="button" className="ghost avatar-editor-remove" disabled={busy} onClick={() => setAskRemove(true)}>
          {t("avatar_remove")}
        </button>
      )}
      {error && <p className="error small">{error}</p>}
      {askRemove && (
        <ConfirmDialog danger message={t("avatar_remove_ask", { name })} yesLabel={t("avatar_remove")}
                       onNo={() => setAskRemove(false)} onYes={() => { setAskRemove(false); save(null); }} />
      )}
    </div>
  );
}
