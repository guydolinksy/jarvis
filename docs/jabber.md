# Alfred imports and two-way Jabber chats

Alfred imports are available to verified onboarded users even when `jabber.enabled: false`. Users create a revocable upload-only token in Connections. Allow HTTPS to `/api/v1/alfred/jabber/token` and `/api/v1/alfred/jabber/records`. Alfred reads local history. Never collect personal XMPP passwords or run personal sessions in Kubernetes.

Set `jabber.enabled: true` to deploy the connector. The chart requires one replica with the Recreate strategy. Do not attach an autoscaler or share a service JID with another release. Upgrades briefly disconnect the session. Where supported, enable Message Archive Management (MAM) for the service account to recover missed direct messages. Without MAM, messages during downtime may be lost.

Precreate the Secret named by `workloads.jabber.secret` with two keys. `MONGO_URL` supplies a MongoDB URI with read access to `jarvis.connector_credentials`. `CREDENTIAL_KEY` is a random secret of at least 32 ASCII characters matching the `jabber` entry in the backend’s `CONNECTOR_CREDENTIAL_KEYS`. Give Jabber only its own decryption key. It stays off the wire. In Jabber admin settings, add a configuration for each service JID with its password and server DNS name. Multiple accounts may share a Cisco server. Keep credentials out of Helm and model inputs.

Set `JABBER_URL` on BE to the private origin `http://<release>-jabber:8000` without a path. BE calls `POST /message` for service-account messages and `POST /onboarding` for invitations. Each JSON request requires exactly one `X-Jarvis-Config-Id` header for the selected account. HTTP 200 carries a single `status` field. A `success` means submission only. A `failure` precedes submission. Treat `unconfirmed` or a missing response as uncertain and do not replay. See the [send contract](../connector/jabber/README.md#send-contract).

Internal calls use no bearer authentication. Keep the ClusterIP private. Jabber calls BE directly on port 8000 under `/api/v1/internal/jabber`. Private `POST /send` on Jabber port 8091 supports assistant sends after a live XMPP archive check over TLS. Personal sends return HTTP 501. Disable automatic retries for sends. Use the configured API URL and Cisco XMPP transport. The connector defaults to `xmpp_transport=starttls` and `xmpp_port=5222`. It also supports `direct_tls` and `plaintext`. Match the server port and network policy to the chosen mode. Plaintext exposes credentials and messages.

The connector opens one persistent outbound XMPP session per saved configuration for both direct chats and administrator-authorized sends. Inbound XMPP traffic returns on that connection. No public callback is needed. Allow long-lived connections through site firewalls. For private CAs, mount the PEM bundle and set `JARVIS_CA_FILE` for Cisco and backend TLS.

For incoming chats and proactive email invitations, enter a trusted XEP-0055 search domain in the account’s Jabber admin settings and use STARTTLS or direct TLS. The directory must support complete legacy email searches with verified mail and unique bare JIDs in the service domain. See [directory requirements](../connector/jabber/README.md#directory-requirements). An invitation needs a unique, verified directory match. It can precede the first chat or Chat sign-in.

For invited rooms, enter the exact trusted room service domains in Jabber settings. The backend stores this list (`muc_domains`) in MongoDB. The list starts empty, which disables room joins and leaves direct messages available. When upgrading, copy any domains from the old Helm override into Jabber settings and remove the override. Require authoritative member identities before [group routing](channel-routing.md). Room nicknames alone cannot establish ownership.

Saving an account activates sending and receiving. Removing it stops both. Individual chat preferences still apply. Archive catch-up means reading eligible direct messages missed while the service account was disconnected from Cisco. It uses only that account’s archive and the saved cursor. Personal history stays with Alfred.

If replacing generated policies, allow only this release’s BE pods to reach Jabber on TCP 8000 and 8091. Preserve both routes in `network.egressByComponent.be` and permit DNS, the configured API port, MongoDB and trusted XMPP destinations for Jabber. Use a service mesh for encrypted transport on the internal HTTP hop if required.

[Back to the deployment overview](../README.md#deployment)
