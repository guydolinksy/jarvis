FROM registry.librechat.ai/librechat-ai/librechat:v0.8.9
# This isolated development issuer shares the HTTP loopback gateway with Jarvis.
RUN node -e 'const fs = require("fs"), file = "api/strategies/openidStrategy.js", src = fs.readFileSync(file, "utf8"), at = src.indexOf("[client.customFetch]: customFetch,", src.indexOf("openidConfig = await client.discovery(")); if (at < 0) throw Error("Unexpected OIDC strategy"); fs.writeFileSync(file, src.slice(0,at) + "execute: process.env.OPENID_ISSUER === \"http://dex.localhost:8080/mock/dex\" ? [client.allowInsecureRequests] : [], " + src.slice(at))'
