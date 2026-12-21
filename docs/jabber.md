# Alfred imports and two-way Jabber chats

Alfred imports are available to verified onboarded users even when `jabber.enabled: false`. Users create a revocable upload-only token in Connections. Allow HTTPS to `/api/v1/alfred/jabber/token` and `/api/v1/alfred/jabber/records`. Alfred reads local history. Never collect personal XMPP passwords or run personal sessions in Kubernetes. Remove Jabber from WORKER_TOKENS and retire the former worker Secret after cutover.

Set `jabber.enabled: true` to deploy the connector. The chart requires one replica with the Recreate strategy. Do not attach an autoscaler or share a service JID with another release. Upgrades briefly disconnect the session. Where supported, enable Message Archive Management (MAM) for the service account to recover missed direct messages. Without MAM, messages during downtime may be lost.

Precreate `jarvis-jabber-mcp` (override with `workloads.jabber.secret`) with distinct random JABBER_MCP_TOKEN and JABBER_CONFIG_TOKEN values of at least 32 characters each. Only BE and Jabber receive these keys. In Jabber admin settings, add a configuration for each service JID with its password, server DNS name and allowed recipients. Multiple accounts may share a Cisco server. Keep credentials out of Helm and model inputs.

BE proxies authorized requests from /api/mcp to `JABBER_MCP_URL=http://<release>-jabber:8000/mcp` using the MCP token and the selected account’s `X-Jarvis-Config-Id` header. See [account selection](../jabber/README.md#account-selection). Keep the ClusterIP private. Disable automatic retries for sends. Use the configured API URL and Cisco XMPP transport. The connector defaults to `xmpp_transport=starttls` and `xmpp_port=5222`. It also supports `direct_tls` and `plaintext`. Match the server port and network policy to the chosen mode. Plaintext exposes credentials and messages.

The connector opens one persistent outbound XMPP session per saved configuration for both direct chats and administrator-authorized sends. Inbound XMPP traffic returns on that connection. No public callback or additional inbound port is needed. Grant read access to `jarvis.connector_credentials` for the encrypted service credentials. Allow long-lived connections through site firewalls. For private CAs, mount the PEM bundle and set `JARVIS_CA_FILE` for Cisco and backend TLS.

For incoming chats and proactive email invitations, enter a trusted XEP-0055 search domain in the account’s Jabber admin settings and use STARTTLS or direct TLS. The directory must support complete legacy email searches with verified mail and unique bare JIDs in the service domain. See [directory requirements](../jabber/README.md#directory-requirements). An invitation needs an allowed recipient and a verified directory match. It can precede the first chat or Chat sign-in.

For invited rooms, enter the exact trusted room service domains in Jabber settings. The backend stores this list (`muc_domains`) in MongoDB. The list starts empty, which disables room joins and leaves direct messages available. When upgrading, copy any domains from the old Helm override into Jabber settings and remove the override. Require authoritative member identities before [group routing](channel-routing.md). Room nicknames alone cannot establish ownership.

Saving an account activates sending and receiving. Removing it stops both. Individual chat preferences still apply. Archive catch-up means reading eligible direct messages missed while the service account was disconnected from Cisco. It uses only that account’s archive and the saved cursor. Personal history stays with Alfred.

If replacing generated policies, allow only this release’s BE pods to reach Jabber on TCP 8000. Preserve that route in network.egressByComponent.be and permit DNS, the configured API port, MongoDB and trusted XMPP destinations for Jabber. Use a service mesh for encrypted transport on the internal HTTP hop if required.

[Back to the deployment overview](../README.md#deployment)
