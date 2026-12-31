import { COLUMN_NAMES } from './declarationsTable.js';

const json = (schema) => ({ 'application/json': { schema } });
const ref = (name) => ({ $ref: `#/components/schemas/${name}` });

const sessionResponse = (description) => ({ description, content: json(ref('Session')) });
const errorResponse = (description, ...codes) => ({
  description,
  content: json({
    type: 'object',
    required: ['error'],
    properties: { error: { type: 'string', enum: codes } },
  }),
});
const body = (properties) => ({
  required: true,
  content: json({ type: 'object', required: Object.keys(properties), properties }),
});

const loginRequired = errorResponse('Not signed in to Bullet', 'login_required');
const connectionResponse = (description) => ({ description, content: json(ref('Connection')) });
const session = [{ session: [] }];
const notConnected = errorResponse('Not connected to App2Do: call connect first', 'app2do_not_connected');
const modeResponse = (description) => ({ description, content: json(ref('Mode')) });

export const openapi = {
  openapi: '3.0.3',
  info: {
    title: 'Bullet API',
    version: '0.2.0',
    description:
      'Users sign in with their Bullet account; the session is an httpOnly cookie. ' +
      'The server has its own App2Do account (in `.env`), shared by all Bullet users.\n\n' +
      '**"Try it out" makes real requests:** `/api/app2do/connect` signs in to the App2Do this server ' +
      "is configured for. The server can only sign in and out of App2Do, read or switch its mode, and read the import declarations; it cannot send any.",
  },
  tags: [
    { name: 'Session', description: 'Bullet users' },
    { name: 'App2Do', description: "The server's shared App2Do connection" },
    { name: 'Data', description: 'Downloaded data; never contacts App2Do' },
    { name: 'Docs' },
  ],
  paths: {
    '/api/login': {
      post: {
        tags: ['Session'],
        summary: 'Sign in to Bullet',
        description: 'Does not contact App2Do.',
        requestBody: body({
          username: { type: 'string' },
          password: { type: 'string', format: 'password' },
        }),
        responses: {
          200: sessionResponse('Signed in'),
          400: errorResponse('Missing or invalid input', 'missing_credentials', 'bad_request'),
          401: errorResponse('Wrong user name or password', 'invalid_credentials'),
        },
      },
    },
    '/api/session': {
      get: {
        tags: ['Session'],
        summary: 'Current session state',
        responses: { 200: sessionResponse('Current state') },
      },
    },
    '/api/logout': {
      post: {
        tags: ['Session'],
        summary: 'Sign out of Bullet',
        description: 'Leaves the shared App2Do connection open.',
        responses: { 200: sessionResponse('Signed out') },
      },
    },
    '/api/app2do/status': {
      get: {
        tags: ['App2Do'],
        summary: 'State of the App2Do connection',
        description: "The server's own view; does not contact App2Do.",
        security: session,
        responses: { 200: connectionResponse('Current state'), 401: loginRequired },
      },
    },
    '/api/app2do/connect': {
      post: {
        tags: ['App2Do'],
        summary: 'Sign in to App2Do with the account in .env',
        description: 'Does nothing when already connected.',
        security: session,
        responses: {
          200: connectionResponse('Connected, or `otp_required` when App2Do wants a one-time code'),
          401: loginRequired,
          502: errorResponse(
            'App2Do refused the account in .env, or did not answer properly',
            'app2do_rejected',
            'app2do_unavailable',
          ),
          503: errorResponse('No App2Do account in .env', 'app2do_not_configured'),
        },
      },
    },
    '/api/app2do/otp': {
      post: {
        tags: ['App2Do'],
        summary: 'Confirm the one-time code from App2Do',
        security: session,
        requestBody: body({ otp: { type: 'string' } }),
        responses: {
          200: connectionResponse('Connected'),
          400: errorResponse('Missing, wrong or expired code', 'missing_otp', 'invalid_otp', 'bad_request'),
          401: loginRequired,
          409: errorResponse('No code is being waited for', 'otp_not_expected'),
          502: errorResponse('App2Do did not answer properly', 'app2do_unavailable'),
        },
      },
    },
    '/api/app2do/disconnect': {
      post: {
        tags: ['App2Do'],
        summary: 'Sign out of App2Do, for all Bullet users',
        security: session,
        responses: { 200: connectionResponse('Disconnected'), 401: loginRequired },
      },
    },
    '/api/app2do/mode': {
      get: {
        tags: ['App2Do'],
        summary: 'Read the App2Do mode',
        description: 'Asks App2Do every time. Treat `unknown` as real.',
        security: session,
        responses: {
          200: modeResponse('Current mode'),
          401: loginRequired,
          409: notConnected,
          502: errorResponse('App2Do did not answer properly', 'app2do_unavailable'),
        },
      },
      put: {
        tags: ['App2Do'],
        summary: 'Switch the App2Do mode',
        description:
          'Changes the setting in App2Do itself, so it may also change for people using the same ' +
          'account on the App2Do site. The new mode is read back before answering. ' +
          'After an error, read the mode again: the switch may still have happened.',
        security: session,
        requestBody: {
          required: true,
          content: {
            'application/json': {
              schema: {
                type: 'object',
                required: ['mode'],
                properties: {
                  mode: { type: 'string', enum: ['virtual', 'real'] },
                  confirmReal: { type: 'boolean', description: 'Must be true to switch to real' },
                },
              },
              example: { mode: 'virtual' },
            },
          },
        },
        responses: {
          200: modeResponse('The mode App2Do is now in'),
          400: errorResponse('Invalid input', 'invalid_mode', 'real_mode_not_confirmed', 'bad_request'),
          401: loginRequired,
          409: notConnected,
          502: errorResponse(
            'App2Do did not switch, or did not answer properly',
            'mode_not_changed',
            'app2do_unavailable',
          ),
        },
      },
    },
    '/api/app2do/declarations/download': {
      post: {
        tags: ['App2Do'],
        summary: 'Download the import or export declarations, or update the copy in the data folder',
        description:
          "Only reads, and never changes App2Do's mode. With an earlier copy it reads only the newest 1000 declarations and those " +
          "App2Do dates as changed since. If the result does not match App2Do's total, it downloads the whole list. The export list also holds transits. Saves a JSON and a CSV file in the server's " +
          '`data` folder, replacing the previous download it made, and answers when ' +
          'finished: for the real import list a few seconds, or about 15 for all of it. An incomplete list is refused, not saved.',
        security: session,
        requestBody: {
          required: true,
          content: json({
            type: 'object',
            required: ['kind'],
            properties: {
              kind: { type: 'string', enum: ['import', 'export'] },
              mode: {
                type: 'string',
                enum: ['virtual', 'real'],
                description: 'Which environment to read. Default: the mode App2Do is in',
              },
              full: { type: 'boolean', default: false, description: 'Download the whole list again' },
            },
          }),
        },
        responses: {
          200: { description: 'Finished', content: json(ref('Download')) },
          400: errorResponse('Unknown kind or mode, or invalid full', 'invalid_list'),
          401: loginRequired,
          403: errorResponse('The App2Do account may not open this list', 'app2do_no_access'),
          409: errorResponse(
            'Not connected to App2Do, or a download is already running',
            'app2do_not_connected',
            'download_running',
          ),
          502: errorResponse('App2Do did not answer properly', 'app2do_unavailable'),
        },
      },
    },
    '/api/declarations': {
      get: {
        tags: ['Data'],
        summary: 'Search the last downloaded declarations',
        security: session,
        parameters: [
          ['kind', { type: 'string', enum: ['import', 'export'], default: 'import' }, 'Which declarations to search'],
          ['mode', { type: 'string', enum: ['virtual', 'real'], default: 'real' }, 'Which environment they came from'],
          ['search', { type: 'string', maxLength: 200 }, 'Every word must appear in the row'],
          ['sort', { type: 'string', enum: COLUMN_NAMES, default: 'id' }, 'Column to sort by; empty values come last'],
          ['direction', { type: 'string', enum: ['asc', 'desc'], default: 'desc' }, 'Sort direction'],
          ['page', { type: 'integer', minimum: 1, default: 1 }, 'Page number'],
          ['pageSize', { type: 'integer', minimum: 1, maximum: 999, default: 100 }, 'Rows per page'],
          ...COLUMN_NAMES.map((name) => [
            name,
            { type: 'string', maxLength: 200 },
            'Every word must appear in this column',
          ]),
        ].map(([name, schema, description]) => ({ name, in: 'query', schema, description })),
        responses: {
          200: { description: 'One page of matches', content: json(ref('DeclarationsPage')) },
          400: errorResponse('Invalid parameters', 'invalid_query'),
          401: loginRequired,
          404: errorResponse('This list has not been downloaded yet', 'no_download'),
        },
      },
    },
    '/api/sync': {
      get: {
        tags: ['Data'],
        summary: 'The App2Do connection and mode, and whether our copies of the real lists equal App2Do',
        description:
          'Open pages ask this every few seconds. The server compares three counts per list (changed, not released, all) with App2Do ' +
          'every 10 seconds while they do, and otherwise every 5 minutes, and downloads when one differs, and the whole list once a day. ' +
          'It only reads. It signs in to App2Do by itself, except after a refused ' +
          'login, a request for a code, or a disconnect: then only `/api/app2do/connect` does.',
        security: session,
        responses: {
          200: {
            description: 'State of App2Do and of each real list',
            content: json({
              type: 'object',
              properties: { import: ref('ListSync'), export: ref('ListSync'), app2do: ref('App2DoState') },
            }),
          },
          401: loginRequired,
        },
      },
    },
    '/api/openapi.json': {
      get: {
        tags: ['Docs'],
        summary: 'This API description',
        responses: { 200: { description: 'OpenAPI document', content: json({ type: 'object' }) } },
      },
    },
  },
  components: {
    securitySchemes: { session: { type: 'apiKey', in: 'cookie', name: 'bullet_session' } },
    schemas: {
      Session: {
        type: 'object',
        required: ['status'],
        properties: {
          status: { type: 'string', enum: ['anonymous', 'authenticated'] },
          username: { type: 'string', description: 'Absent when anonymous' },
        },
      },
      DeclarationsPage: {
        type: 'object',
        properties: {
          mode: { type: 'string', enum: ['virtual', 'real'], description: 'Where the data came from' },
          downloadedAt: { type: 'string', format: 'date-time' },
          total: { type: 'integer', description: 'Rows in the file' },
          outcomes: {
            type: 'array',
            description: 'What the row colours stand for, with the number of rows in the file',
            items: {
              type: 'object',
              properties: {
                key: { type: 'string', description: "Matches a row's outcomeKey" },
                label: { type: 'string' },
                count: { type: 'integer' },
              },
            },
          },
          matching: { type: 'integer', description: 'Rows that match the search' },
          page: { type: 'integer' },
          pageSize: { type: 'integer' },
          rows: { type: 'array', items: { type: 'object' } },
        },
      },
      App2DoState: {
        type: 'object',
        description: 'As of the last regular check; asking for it does not contact App2Do',
        properties: {
          status: { type: 'string', enum: ['not_configured', 'disconnected', 'otp_required', 'connected'] },
          mode: {
            type: 'string',
            nullable: true,
            enum: ['virtual', 'real', 'unknown', null],
            description: 'null while it is being checked; treat null and unknown as real',
          },
          checkedAt: { type: 'string', format: 'date-time', nullable: true },
        },
      },
      ListSync: {
        type: 'object',
        properties: {
          state: { type: 'string', enum: ['checking', 'in_sync', 'updating', 'not_in_sync'] },
          reason: {
            type: 'string',
            nullable: true,
            enum: [
              'app2do_not_connected',
              'app2do_rejected',
              'app2do_otp_required',
              'app2do_not_configured',
              'app2do_no_access',
              'app2do_unavailable',
              'error',
              null,
            ],
            description: 'Why it is not in sync',
          },
          checkedAt: { type: 'string', format: 'date-time', nullable: true, description: 'Last time it was equal' },
          downloadedAt: { type: 'string', format: 'date-time', nullable: true, description: 'Age of our copy' },
        },
      },
      Download: {
        type: 'object',
        properties: {
          mode: { type: 'string', enum: ['virtual', 'real'] },
          rows: { type: 'integer', description: 'Rows saved' },
          full: { type: 'boolean', description: 'Whether the whole list was downloaded' },
          changes: {
            type: 'object',
            nullable: true,
            description: 'Compared with the earlier copy; null without one',
            properties: {
              added: { type: 'integer' },
              changed: { type: 'integer' },
              removed: { type: 'integer' },
            },
          },
          downloadSeconds: { type: 'number' },
          files: { type: 'array', items: { type: 'string' } },
        },
      },
      Mode: {
        type: 'object',
        required: ['mode'],
        properties: { mode: { type: 'string', enum: ['virtual', 'real', 'unknown'] } },
      },
      Connection: {
        type: 'object',
        required: ['status'],
        properties: {
          status: {
            type: 'string',
            enum: ['not_configured', 'disconnected', 'otp_required', 'connected'],
          },
        },
      },
    },
  },
};
