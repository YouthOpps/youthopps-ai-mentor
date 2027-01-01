# YouthOpp Mentor Live — Privacy Policy

Publisher: Alperen Yarimbas. The plugin connects to the YouthOpps public opportunity discovery service.

This notice complements the existing [YouthOpp Trust and contact policy](https://youthopps.org/docs/trust/). The website policy describes browser-based search; this notice explains the separate ChatGPT/Codex plugin integration.

## Information the plugin uses

- The plugin does not require a YouthOpps account, login or application.
- For a fresh search, ChatGPT/Codex sends the necessary search parameters to the YouthOpps MCP endpoint: optional title/publisher keywords, host-country code, listing category, known-deadline filter and result limit.
- The plugin is designed not to ask for or transmit personal profiles, citizenship, passport numbers, financial details, home addresses, or application materials to this endpoint. Please do not include personal information in search keywords or public support issues.
- The server returns opportunity records, source links and a snapshot timestamp. It caches the public opportunity index to serve searches; the inspected server implementation contains no per-user profile database or application-level search-history storage.

## Processing and retention

The endpoint is hosted on Cloudflare Workers. Requests are processed by the infrastructure necessary to deliver the search; infrastructure and platform operators may process technical request information under their own policies. ChatGPT/Codex handles chats under OpenAI's applicable privacy settings and policies. Visiting original publishers' sites is subject to their own policies.

Depending on deployment and hosting-provider settings, technical request metadata (including IP addresses) or search parameters may be logged. The published YouthOpp policy does not specify the retention duration of infrastructure logs. This notice does not claim that all requests are unlogged or immediately deleted. For information about retention, access or deletion requests, use the private contact channel below.

## Support and privacy questions

Use the contact routes listed in the [YouthOpp Trust and contact policy](https://youthopps.org/docs/trust/#contact). For private or sensitive matters, use the private contact channel rather than public GitHub issues. For questions about information handled by ChatGPT/Codex or an external publisher, refer to the relevant service's privacy controls and contact channels.

## Scope

The plugin is a discovery tool. It does not accept applications, verify individual eligibility, or make decisions about scholarship awards, funding or hiring.
