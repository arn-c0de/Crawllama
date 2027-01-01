# Phone Intelligence System - Developer Documentation

> **Status:** Current | **Version:** v1.4.12 | **Last Updated:** 2027-01-01 | **Last Reviewed:** 2027-01-01

**Navigation:** [Home](../../README.md) | [Docs](../README.md) | [OSINT Guide](OSINT_USAGE.md) | [Module README](../../core/osint/README.md)

Phone lookups validate a number, determine location, carrier and line type, and search the web for its common spellings. Full results need `uv sync --extra osint` (`phonenumbers`).

## Processing

| Step | Code |
|------|------|
| Extract the number from the query | `core/osint/query_parser.py` |
| Detect the region, validate, add metadata and variations | `core/osint/phone_intel.py` |
| Suggest queries and search the web | `core/agent/osint_phone_flow.py` |
| Normalize and store on `remember` | `core/memory/sanitization.py`, `core/memory/operations.py` |

## Input Formats

`phone:` and `phonenumber:` accept quoted and unquoted numbers:

```bash
phone:04321/99 00 000
phone:"(212) 555-1234"
phone:+44 20 7946 0958
phone:0049 151 12345678
phonenumber:030 12345678
```

- Spaces, slashes, dots, dashes and parentheses are allowed. An unquoted number ends before the next word or operator.
- Extensions (`ext`, `x`, `#`) are removed for the analysis.
- Several numbers can be separated by `,` or `;`. The agent analyzes only the first one.

## Auto-Region Detection

International numbers with `+` or `00` work for every country the library knows. National formats are detected for 11 countries:

- **Leading 0:** the first region for which the number is valid, in the order DE, GB, PL, FR, IT, ES, AT, CH, NL, BE.
- **10 digits without a leading 0:** US.

| Input | Result |
|-------|--------|
| `030 12345678` | Germany, Berlin |
| `020 7946 0958` | United Kingdom, London |
| `2125551234` | USA, New York |
| `022 123 4567` | Germany, Cologne: a Warsaw number is also valid in Germany, which is tried first |
| `5551234567`, `99999999`, `123` | Invalid |

National numbers can be ambiguous. Use the international format (`+48 22 123 4567`), or pass `region` in Python.

## Web Search

For a valid number the agent

1. shows up to three alternative queries built from the metadata, without a language model: location with type, carrier, and another spelling;
2. searches the first three variations in parallel, with three results each and at most ten shown in total.

The search uses DuckDuckGo only. The number is never sent to Brave or Serper, and the search is skipped if DuckDuckGo is not an enabled provider. Results are numbered for [follow-ups](OSINT_CONTEXT_USAGE.md). Phone lookups have a separate [hourly limit](OSINT_USAGE.md#compliance--limits) of 50.

## Format Variations

Besides the original, the normalized number and the form without `+`:

| Country | Additional formats |
|---------|--------------------|
| Germany | `015112345678`, `0151 12345678`, `+49 151 12345678` |
| United Kingdom | `02079460958`, `+44 20 7946 0958` |
| USA/Canada | `(212) 555-1234`, `212-555-1234`, `212.555.1234` |
| Poland | `221234567`, `+48 22 123 4567` |
| France | `0142868200`, `+33 1 42 86 82 00` |

Other countries get only the general forms. The order is not fixed.

## Normalization & Storage

Lookups do not store the number. Save it explicitly and list it with `recall phones`:

```bash
remember phone:+49 4321 9900000
```

The memory store saves the number in E.164 format (`+4943219900000`) together with the original spelling. Numbers without an international prefix are tried as DE, US and GB. Different spellings of one number, such as `04321/99 00 000`, `043219900000` and `0049 4321 9900000`, count as duplicates. Without `phonenumbers`, only the digits are compared.

## API Reference

### `PhoneIntelligence.analyze_phone(phone, region=None)`

`region` is an optional country code such as `"DE"`. The result contains:

| Field | Content |
|-------|---------|
| `input` | Original input |
| `valid` | Whether the number is valid |
| `formatted` | International format |
| `country` | Location: a city or region such as "Berlin" if known, otherwise the country |
| `region` | The region passed by the caller; an auto-detected region is not filled in |
| `carrier` | Carrier originally assigned to the number range, if known |
| `type` | `mobile`, `fixed_line`, `fixed_line_or_mobile`, `toll_free`, `premium_rate`, `shared_cost`, `voip`, `personal_number`, `pager`, `uan`, `voicemail` or `unknown` |
| `variations` | Spellings for searches |
| `confidence` | 0.0-1.0: valid 0.4, country, carrier and type 0.2 each |

Example: `+49 151 12345678` gives `+49 1511 2345678`, Germany, `mobile`, T-Mobile, confidence 1.0.

Without `phonenumbers`, a number is valid if it has 7 to 15 digits (`^\+?\d{7,15}$`). The country is then known only for the prefixes +49, +44, +33 and +1, and there is no carrier or type.

### `MemoryStore.remember_phone(phone, metadata=None, user_id="anonymous")`

Returns `True` if the number was added and `False` for a duplicate. Fewer than six digits raise `ValueError`.

## Testing

```bash
uv run pytest tests/osint/test_osint.py -v
uv run pytest tests/unit/test_regressions_1_4_12.py -k phone -v
```

## References

[phonenumbers](https://github.com/daviddrysdale/python-phonenumbers), [libphonenumber](https://github.com/google/libphonenumber), [E.164](https://en.wikipedia.org/wiki/E.164)
