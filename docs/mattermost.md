# Separate Mattermost conversations

Mattermost reuses the direct channel for the same pair of accounts. Reopening it resumes that user’s existing Chat conversation. For fresh context, create a distinct supported channel and invite the dedicated service account. A new thread in the original channel keeps its history.

The service account needs access to channel metadata, membership and posts. The connector submits each message once with the actual channel ID and authoritative roster. The backend routes independently to each eligible member who has that chat active. The creator has no special role. An invitation never grants access to personal history.

See [group routing and discovery defaults](channel-routing.md) and the [Mattermost connector guide](../connector/mattermost/README.md) for implementation details.

[Back to the deployment overview](../README.md#deployment)
