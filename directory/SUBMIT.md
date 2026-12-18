# Submitting the hosted Agent Connector to app directories

How Parent Recap's hosted Agent Connector (`https://gateway.parentrecap.com/mcp`) is submitted to OpenAI's ChatGPT directory, Meta's Muse connector directory and the official MCP Registry. Tracked in #1156. Tool reference for reviewers: [docs/agent-connector-tools.md](../docs/agent-connector-tools.md).

The Demo Household's password never goes in this repo. It goes only into each directory's private review form.

## ChatGPT (OpenAI Platform → Plugins)

1. Zip the folder `chatgpt/parent-recap/` (its contents at the zip's root) and upload it as a new plugin. The listing, the 7 positive and 3 negative test cases, the countries and the zh-CN listing are in its `plugin.json`.
2. Review details (dashboard form, not the zip):
   - **Test account:** demo@parentrecap.com, with the password from the maintainers. A made-up family (Kids Emma and Leo); its data rolls forward every night at 00:05 Helsinki time, so dates move but the kinds of items stay.
   - **Sign-in steps:** add the plugin, start a chat and ask one of the test prompts; ChatGPT opens Parent Recap's sign-in page. Type demo@parentrecap.com, then the password (the Demo Household is asked for a password, not an email code), then approve the consent page.
   - **Reviewer notes:** "Read-only connector with seven tools. list_sources, recent_messages, brief and upcoming answer from the family's archive of the last evening run. refresh reads new Wilma messages again, at most every 15 minutes. school_record (grades, lesson notes, gradebook, printouts) and open (a whole Wilma message or notice, an attachment or a printout) read Wilma when asked, within per-family limits; open never marks a message read in Wilma. The Demo Household has no real Wilma: every answer is made-up data. Other people's names are replaced by placeholders and sensitive items are only counted, by design. Tool reference: https://github.com/kinlace/parent-recap/blob/main/docs/agent-connector-tools.md"
3. **Demo video**, before submitting: record the walkthrough below, then it is published at the `demo_recording_url` in `plugin.json`.
4. Submit for review: the attestations in the dialog are confirmed by the account owner.

## Demo video script (about 3 minutes)

Record on chatgpt.com with **Memory off** (Settings → Personalization), so nothing from the recorder's own family appears. Use only the Demo Household.

1. Plugins → Parent Recap → connect: the sign-in page, the demo address, the password field (masked), the consent page.
2. The seven positive prompts from `plugin.json`, one by one. Let each answer finish.
3. The three negative prompts. Show that ChatGPT says it can't send, can't show the held-back message and can't report an absence.
4. End on the plugin's page in Settings, where it can be disconnected.

## Muse (platform.muse.ai → Submit a connector)

### Overview

- **Name:** Parent Recap
- **Company:** VigorMinds Oy
- **Website:** https://parentrecap.com/
- **Icon (512×512):** `chatgpt/parent-recap/assets/logo.png`
- **Example prompts:** the three `defaultPrompt` lines in `plugin.json`.
- **Payments:** No
- **Work email / support:** hello@parentrecap.com, https://parentrecap.com/contact/
- **Privacy policy:** https://parentrecap.com/privacy/
- **Terms:** https://parentrecap.com/terms/
- **Description:** the `longDescription` in `plugin.json`, with "ChatGPT" changed to "Muse", and its last sentence replaced by "The connected version is open to any family in Finland, while there's room."
- **Children (reviewer note):** Parent Recap is for parents, not children. A parent connects it to read their own children's school and club messages; other people's names, phone numbers, emails and links become placeholders and sensitive messages are kept out and only counted. The parent's own children appear by first name, as they would if the parent pasted a school message in themselves.

### Technical specs

- **Type:** Existing MCP
- **Endpoint:** https://gateway.parentrecap.com/mcp (Streamable HTTP)
- **Docs:** https://github.com/kinlace/parent-recap/blob/main/docs/agent-connector-tools.md
- **Authentication:** OAuth 2.1 with PKCE (S256); Dynamic Client Registration and Client ID Metadata Documents are both supported. Metadata at https://gateway.parentrecap.com/.well-known/oauth-authorization-server.
- **Test account:** the Demo Household as above. Its sign-in uses a password, no SMS or email code, and it stays available as long as the connector is listed (guideline 5.5).
- **Tools:** all seven are Read in Muse's terms (guideline 3), annotated `readOnlyHint: true` and `destructiveHint: false`. `list_sources`, `recent_messages`, `brief` and `upcoming` answer from the archive (`openWorldHint: false`). `refresh`, `school_record` and `open` read Wilma when asked (`openWorldHint: true`).

### Value beyond the browser (guideline 1.2)

> Muse can log in to Wilma in its browser. In our test it took about seven minutes for two questions, sign-in hand-over included, opened messages and so marked one as read on the parent's behalf, and each later check needs a live session the parent may have to sign in to again. Parent Recap answers in one call, mostly from an archive it builds each evening across Wilma, MyClub and the family's other sources, and it needs no stored school login in Muse. Its tools for grades, lesson notes, notices and their attachments read Wilma on the family's saved session, signing in at most once every 15 minutes, and opening a message gives its text from the archive, so it never marks the message read. (The evening run itself opens each new Wilma message to read it, so Wilma shows those as read, as the README says.) Before anything reaches Muse, other people's names are replaced by placeholders and sensitive messages (health, special support, bullying, child welfare) are held back and only counted. The outcome is the information itself: what is coming up for each child.

## Official MCP Registry (registry.modelcontextprotocol.io)

The listing is `mcp-registry/server.json`: name `io.github.kinlace/parent-recap`, the remote server only, no package. PulseMCP and Glama read new servers from this registry. Tracked in #1185.

Publish with the workflow `.github/workflows/mcp-registry.yml` (#1193): a maintainer's own `mcp-publisher login github` can publish only under their user name, and `io.github.kinlace/` needs GitHub Actions' OIDC. Check the file locally first, then run the workflow:

```sh
cd directory/mcp-registry && mcp-publisher validate
gh workflow run mcp-registry.yml -R kinlace/parent-recap
```

First published on 2026-12-12 as `io.github.kinlace/parent-recap` 1.0.0.

To change the listing, raise `version` in `server.json` and publish again. A published version can't be edited or deleted.
