// Run once against the pilot LibreChat database before enabling Jabber.
db.messages.createIndex(
  {conversationId: 1, parentMessageId: 1},
  {name: "jarvis_linear", unique: true, partialFilterExpression: {
    conversationId: {$gte: "4a414242-4552-", $lt: "4a414242-4553-"}
  }}
)
