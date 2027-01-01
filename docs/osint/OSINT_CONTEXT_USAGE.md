# Using OSINT Results as Context

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

**Navigation:** [Home](../../README.md) | [Docs](../README.md) | [OSINT Guide](OSINT_USAGE.md) | [Social Intel](SOCIAL_INTELLIGENCE.md) | [Quickstart](../getting-started/QUICKSTART.md)

After a search, refer to the numbered results to load and analyze their pages.

## Commands

Run a search first, for example `site:example.com`. Then:

| Input | Effect |
|-------|--------|
| `source 1` / `quelle 1` | Load the page and summarize it |
| `quelle 1 2 3`, `sources 1, 3 and 5`, `result 1-3`, `2. ergebnis` | Load several pages and summarize them together |
| `compare sources 2 and 5` | Show connections between two results; only the first two numbers are used |
| `suche nach Öffnungszeiten in quelle 1-3` | Look for specific information |
| `finde Kontakt in quelle 2` | Extract contact information |
| `<sources 1-3` | List saved titles and URLs, without loading pages or calling the model |
| `<Compare sources 1 and 2` | Answer from the saved session context only, without loading pages |
| `what contact information does this page contain?` | Follow-up question on the loaded pages |

`quelle`, `ergebnis`, `source` and `result` are equivalent, singular or plural. The targeted search starts with `search for`, `look for`, `find`, `contact` or `information about`, or in German with `suche nach`, `finde`, `kontakt` or `informationen über`.

## Example

```
: site:company-example.com
: quelle 2 3
: find CEO and company headquarters
: quelle 4
```

To compare two websites, load the pages of the first and summarize them before you search the second: a new search replaces the numbered results and the loaded pages.

## Limits and Storage

- By default, 8 results are stored and 6 shown. Change `osint.session_max_results` and `osint.context_max_results` in `config.json`.
- A range can span up to 20 numbers. One number outside the stored results rejects the whole selection.
- Pages are loaded again on each `source N`. Excerpts of the last three loaded pages stay in the session for follow-ups.
- Selecting fewer results is faster; `<sources 1-3` is the quickest overview.
- The session is saved after each answer to `data/session.json` (`paths.session_file`). `/clear` resets history and cache.

**Security note:** The session file is git-ignored and readable only by your user account, but not encrypted. Delete it or encrypt the storage if it contains sensitive data.

## Troubleshooting

| Message or problem | Solution |
|--------------------|----------|
| `No previous search results available` | Run a search first |
| `Invalid results: ... Available results: 1-8` | Use only numbers from the stated range |
| Results are from an older search | Repeat the search; `/clear-cache` clears cached answers |
