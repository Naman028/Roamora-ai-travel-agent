# Travel fact files

No facts are included. A fact is published only after a person has read its sources and approved it, and the prepared facts have not been approved yet.
Without files the application says that it has no checked answer.

To add your own, create `sources.json` and one file per country in `countries/`, named after its two-letter code. The models `SourceRecord` and
`CountryFile` in `../contracts.py` define the format. An invented example:

```json
{"example-source": {"title": "Example page", "url": "https://example.org/numbers", "authority": "Example ministry", "kind": "government", "licence": "Example licence", "reuse": "open"}}
```

```json
{
  "country": "CL",
  "entries": [{
    "topic": "emergency", "value": {"any": ["000"]}, "verified_on": "2026-12-29",
    "evidence": [{"source": "example-source", "quote": "Call 000.", "retrieved_on": "2026-12-29"}]
  }],
  "missing": {"currency": "no source yet", "electricity": "no source yet", "tipping": "no source yet", "languages": "no source yet", "timezone": "no source yet"}
}
```

`python -m backend.app.features.facts.manage check` validates the files. The steps from import to approval are at the top of `../manage.py`.
