# Jarvis management console

The web client uses browser modules and native HTML forms. It has no package installation, bundling step, runtime environment variables, or deployment secrets. Use this directory as the Docker build context. Nginx serves public/ on port 8080 as UID/GID 101 with a read-only root and writable /tmp. GET /healthz checks static serving. Replicas are stateless.

Route HTTPS /api to the backend and / to this service on the same host. Preserve the original browser Origin and configure the backend with the exact public HTTPS origin. Register the URL ending in /api/v1/auth/callback with the identity provider. Initial SSO credentials and administrator access must be provisioned on the backend before the first login. LibreChat runs on its own host and owns agent and MCP settings.

The browser loads GET /api/v1/me using the session cookie. A 401 opens the login screen. Sign-in navigates to GET /api/v1/auth/login and sign-out uses POST /api/v1/auth/logout. All remaining routes below are relative to /api/v1.

| Screen | Access | Backend calls |
| --- | --- | --- |
| #overview | Administrator | GET /analytics on entry and refresh |
| #sso | Administrator | GET and PUT /sso |
| #search | Signed in | POST /search |
| #settings | Signed in | GET /settings and PUT /settings/litellm |

The backend enforces roles and document access. The UI displays only configured flags for existing credentials. Leaving an existing SSO secret blank omits it from the update. New keys and secrets are cleared on submission, including on failure. The browser does not persist credentials in application storage or display API error bodies. Search results and provenance are rendered as text.
