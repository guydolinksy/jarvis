from adapter.web import InvalidJob, personal_lookup, post_personal, timestamp


def send_as_user(slack, account, channel, text):
    forbidden = 403, {"error": "forbidden"}
    uncertain = 502, {"error": "uncertain"}
    team, user, channels = account
    if channel not in channels:
        return forbidden
    submitting = False
    try:
        identity = personal_lookup(slack, "auth.test")
        if (identity.get("team_id") != team or identity.get("user_id") != user
                or identity.get("bot_id")):
            return forbidden
        chat = personal_lookup(slack, "conversations.info", channel=channel)["channel"]
        if (chat.get("id") != channel or chat.get("is_archived") or chat.get("is_ext_shared")
                or chat.get("is_org_shared") or chat.get("context_team_id", team) != team):
            return forbidden
        # IM and MPIM metadata may omit is_member. Verify the small roster directly.
        if chat.get("is_member") is not True:
            if "is_member" in chat or not (chat.get("is_im") or chat.get("is_mpim")):
                return forbidden
            members = personal_lookup(slack, "conversations.members", channel=channel)["members"]
            if not isinstance(members, list) or user not in members:
                return forbidden
        submitting = True
        response = post_personal(slack, channel, text)
        if response.status_code in (401, 403):
            return forbidden
        if response.status_code == 429:
            return 503, {"error": "unavailable"}
        response.raise_for_status()
        receipt = response.json()
        if receipt.get("ok") is False and receipt.get("error") in {
                "missing_scope", "not_in_channel", "channel_not_found", "invalid_auth",
                "token_revoked", "token_expired", "account_inactive", "is_archived",
                "no_permission", "restricted_action", "posting_to_general_channel_denied"}:
            return forbidden
        if (receipt.get("ok") is not True or receipt.get("channel") != channel
                or receipt["message"]["user"] != user or receipt["message"].get("bot_id")):
            return uncertain
        return 200, {"message_id": channel + ":" + timestamp(receipt["ts"])}
    except InvalidJob:
        return uncertain if submitting else forbidden
    except Exception:
        return uncertain if submitting else (503, {"error": "unavailable"})
