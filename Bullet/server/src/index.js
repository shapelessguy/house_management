import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { createApp } from './app.js';
import { createApp2DoClient } from './app2do.js';
import { createApp2DoConnection } from './connection.js';
import { createDeclarationsDownloader } from './declarationsDownload.js';
import { createDeclarationsTable } from './declarationsTable.js';
import { createFormLayout } from './formLayout.js';
import { createInvoicing } from './invoicing.js';
import { createSessionStore } from './sessions.js';
import { createSync } from './sync.js';
import { createCyanHouseUsers, createDevelopmentUsers } from './users.js';

// Settings come from the environment; the npm scripts load them from the root .env.
const { APP2DO_URL, APP2DO_USERNAME, APP2DO_PASSWORD, BASE_PATH, DEV_USERS, NODE_ENV, USERS_DB } = process.env;
const production = NODE_ENV === 'production';
const port = Number(process.env.PORT) || 3001;
const host = process.env.HOST || '127.0.0.1';

if (production && !USERS_DB) throw new Error("USERS_DB must name CyanHouse's users.db");
const authenticate = USERS_DB ? createCyanHouseUsers({ file: USERS_DB }) : createDevelopmentUsers(DEV_USERS ?? '');

const connection = createApp2DoConnection({
  app2do: createApp2DoClient({ baseUrl: APP2DO_URL || undefined }),
  username: APP2DO_USERNAME,
  password: APP2DO_PASSWORD,
});

const dataDirectory = fileURLToPath(new URL('../../data', import.meta.url));

const downloads = createDeclarationsDownloader({ connection, directory: dataDirectory });
const sync = createSync({ connection, downloads });
const declarations = createDeclarationsTable({ directory: dataDirectory });
const formLayout = createFormLayout({ baseUrl: APP2DO_URL || undefined, file: path.join(dataDirectory, 'app2do-form.json') });

const app = createApp({
  connection,
  downloadDeclarations: downloads.download,
  sync,
  declarations,
  formLayout,
  invoicing: createInvoicing({ file: path.join(dataDirectory, 'invoicing-groups.json'), declarations }),
  authenticate,
  sessions: createSessionStore({ file: path.join(dataDirectory, 'sessions.json') }),
  secureCookies: production,
  basePath: BASE_PATH,
});

app.listen(port, host, (err) => {
  if (err) throw err;
  console.log(`Server listening on http://${host}:${port}`);
  sync.start();
  formLayout.start();
  if (connection.status() === 'not_configured') {
    console.warn('App2Do account missing: set APP2DO_USERNAME and APP2DO_PASSWORD in .env');
  }
});
