# Bullet

React frontend and Express server that connects to App2Do.

Needs Node.js 22.12 or newer.

```
npm install
cp .env.example .env    # then fill in the App2Do account
npm run dev    # frontend on http://localhost:5173, server on http://127.0.0.1:3001
npm test       # runs against a fake App2Do, never the real one
```

### From other PCs on the network

`npm run dev:lan` opens the frontend to the local network at `https://<this PC's IP>:5173`,
with the API docs at `/api/docs/`. The backend port itself stays private. Windows Firewall must
allow inbound TCP 5173.

The certificate is self-signed, so each browser shows a warning the first time. Traffic is
encrypted, but the browser cannot tell that it is really talking to this PC: before accepting,
compare the certificate's SHA-256 fingerprint. It is generated in
`client/node_modules/.vite/basic-ssl/_cert.pem` and renewed when it expires.

For debugging, `npm run dev:lan-http` does the same over plain HTTP. Bullet passwords then cross
the network unencrypted. The App2Do account never does: it stays between this server and App2Do.

## On the server

Bullet runs there as `bullet.service`, started at boot like CyanHouse and Lansi, and CyanHouse's nginx
serves it at `/bullet`: the built page from `client/dist`, and `/bullet/api/` from port 3001. The first time,
in `~/Documents/sharedCode` after `git pull`:

```bash
cd Bullet
cp .env.example .env && chmod 600 .env    # then fill in the App2Do account
npm ci && npm run build                   # before docker compose, which mounts client/dist
sudo cp bullet.service /etc/systemd/system/
sudo systemctl daemon-reload && sudo systemctl enable --now bullet
cd ../CyanHouse
python3 scripts/render_nginx_conf.py && docker compose up -d --force-recreate nginx
```

The permission shows in Settings → Users once CyanHouse's API has been restarted and its page rebuilt
(`npm run build` in `CyanHouse/react_ui`). For a later version: `git pull && npm ci && npm run build &&
sudo systemctl restart bullet`. The log: `journalctl -u bullet`.

## How login works

There are two separate logins:

- **Bullet users** sign in on the page. On the server they are
  CyanHouse's users with the permission **Bullet** (its Settings → Users), with the same token or
  password; `users.db` is only read. In development they are `DEV_USERS` in `.env`. The browser gets an httpOnly session cookie.
- **The server** signs in to App2Do with the account in `.env`, by itself or when a signed-in user
  calls `POST /api/app2do/connect`. All Bullet users share that connection. If App2Do wants a one-time
  code, send it to `POST /api/app2do/otp`. The account and token never reach the browser.

App2Do has no public API documentation: the calls in `server/src/app2do.js`
follow what its own login page does, and may break if that page changes.

A Bullet login lasts 5 hours, also when the server restarts: `data/sessions.json` keeps the user name, the end
and a hash of each session's id. After a restart the server signs in to App2Do again.

## API docs

With the server running: http://127.0.0.1:3001/api/docs (the raw OpenAPI file is at
`/api/openapi.json`). "Try it out" makes real requests: `/api/app2do/connect` signs in to App2Do.
New routes must be added to `server/src/openapi.js`; a test fails otherwise.

## Safety: no declarations are sent to App2Do

App2Do handles real customs declarations. The server can only call the methods in
`ALLOWED_METHODS` (`server/src/app2do.js`): login, one-time code, logout, reading or
switching the mode, reading the declarations lists, and reading a single declaration. Everything else is refused before a request is made.

`GET /api/app2do/mode` answers `virtual`, `real` or `unknown`; treat `unknown` as real.
`PUT /api/app2do/mode` takes `{"mode": "virtual"}` or `{"mode": "real", "confirmReal": true}`.
It changes the setting in App2Do itself, not only in Bullet.
The top bar of the page has a button for connecting and a menu for the mode. It shows the mode from the
regular check below (`app2do` in `GET /api/sync`), so a switch made in App2Do itself shows within seconds.
The page calls the mode "Ambiente", and the virtual one "Prova" ("Test" in English). Bullet never switches the
mode by itself.

## Tabs and languages

The page has a tab for the declarations and one for invoicing ("Fatturazioni"). There one picks import or
export, one or more senders or recipients and a month, and sees all real declarations accepted then. Companies are told
apart by their id in App2Do, since their names are spelled in several ways. The browser remembers the choices.
The `+` of a declaration puts it in the selected group, and a click on the rest opens a window with all its data (see below).
At the right the declarations go into groups with a price per declaration, item or container; one is in a
single group at most. A group belongs to its list and month and may mix companies; it shows up with any of
them. The groups are shared by all Bullet users and kept in `data/invoicing-groups.json`.
**That file is not in git and cannot be downloaded again: include it in the backups.**
The flag at the top right switches between Italian (the default) and English, and the browser remembers
the choice. The gear beside the row colours picks the table's columns, also remembered by the browser;
Stato and Esito are hidden at first. All texts are in `client/src/translations.js`; what comes from App2Do is not translated.

## A declaration in App2Do's form

A click on a declaration, in either tab, opens it with the pages of App2Do's own form: Testata, Sicurezza,
Valori, Articoli and Piede. Sicurezza (some old declarations) and Valori (imports) only show where App2Do
uses them. It is read from App2Do at that moment (`dau/getBolletta`) and can't be changed.
Bullet leaves out `insertSessioneBolletta`, with which App2Do's page records that somebody is working on it.

The layout is not ours: `server/src/formLayout.js` reads it from the public files of App2Do's form (fields,
places, widths, frames, labels, and for which types they show), once a day, and keeps it in `data/app2do-form.json`. So new,
moved or renamed fields appear by themselves. Values without a place in the form are not shown.
Fields that App2Do's code hides at times only show when they hold something. The colours are Bullet's own.
Every field is the control it is in App2Do (combobox, input, checkbox), locked, so that the same form can
later serve to fill in a declaration.
If App2Do's files can't be read, the last good layout stays. Three things are written out in Bullet: the rules
that hide fields, the formulas of Valori, and the call itself. When App2Do changes its code for one of those,
the window shows a warning: compare the two, then update `REVIEWED` in `formLayout.js`.

## Downloading the declarations

`POST /api/app2do/declarations/download` with `{"kind": "import"}` or `{"kind": "export"}` downloads
that list and saves it in `data/` as JSON (as received) and CSV (for Excel). It answers with
the row count and timings. App2Do's export list also holds transits. Add `"mode": "virtual"` or
`"real"` to pick the environment; without it, the one App2Do is in. It only reads, and does not
change App2Do's mode. `data/` holds real customs data, so it is not committed to git.

The page shows the newest file of each list as a searchable table (`GET /api/declarations`). The
Import/Export and Reali/Prova switches only pick the file. The server keeps the
**real** lists in sync (`server/src/sync.js`, state at `GET /api/sync`): every 10 seconds while somebody
has the page open, and otherwise every 5 minutes, it asks App2Do how many declarations changed, are not released yet, and exist, and
updates its copy when one of those differs. The first check of each day downloads the whole lists.


The server signs in to App2Do by itself at the start and when the login has expired. It stops doing so
after one refused login (so the account does not get locked), when App2Do asks for a code, or after
Disconnect. The page then shows a red mark beside the row count until somebody presses Connect.

The round-arrow button updates the list on screen by hand, also the virtual ones. An update reads only the newest 1000
declarations, plus older ones whose last-changed date in App2Do is newer than our copy, and takes a
few seconds. If the result does not match App2Do's total, or without an earlier copy, it downloads the
whole list (about 15 seconds for the real imports). `"full": true` in the request forces that. 
Each download replaces the previous one of that list (noted in `data/downloads.json`); other files
stay until you delete them. An incomplete list is never saved.

## Server settings (environment variables or `.env`)

| Name | Default |
| --- | --- |
| `APP2DO_USERNAME`, `APP2DO_PASSWORD` | none |
| `PORT` | `3001` |
| `HOST` | `127.0.0.1` |
| `USERS_DB` | none; CyanHouse's `users.db`, required with `NODE_ENV=production` |
| `DEV_USERS` | none; ignored when `USERS_DB` is set |
| `BASE_PATH` | none; `/bullet` on the server |
| `APP2DO_URL` | `https://www.app2do.it` |
| `NODE_ENV` | set to `production` behind HTTPS, to mark the cookie `Secure` |
