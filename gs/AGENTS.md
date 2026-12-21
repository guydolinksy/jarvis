# GS ownership and directory scope

Continue with the replacement GS owner and the main created for each task, using the current project routes. Do not use the retired GS chat or permanent main. Local owns Compose, gateway integration and root documentation.

GS has no OIDC configuration, issuer metadata or authentication-provider dependency. Scope users, cohorts and the group catalog by organization alone. This supersedes the earlier GS issuer requirement. Follow the project’s normalized email identity rule for users and key catalog entries by organization and group ID.

Trust the email on the user object. Discover all available LDAP group IDs and names even without cohorts. Publish the organization catalog to MongoDB. Query each distinct concrete group ID in cohort group_ids once. Use Default (null) only to reply to a new verified DM from an unenrolled walk-in. Exclude it from LDAP cohort selection. It grants no membership or access. Never enumerate users or check uniqueness outside returned memberships.
