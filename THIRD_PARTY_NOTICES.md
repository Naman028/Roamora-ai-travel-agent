# Third-party notices

State: 30 December 2026. This file is information, not legal advice. Naming a provider here does not mean that it has approved or checked Roamora.

## Roamora source code

All rights reserved. No licence to use, copy, change or distribute the original source code of this repository is granted.
The third-party parts below keep their own licences. Nothing here limits the rights those licences give you.

## Llama 3.2

**Built with Llama.**

Roamora is developed with Llama 3.2 3B Instruct by Meta, in the 4-bit version published as `unsloth/Llama-3.2-3B-Instruct-unsloth-bnb-4bit`.
No model weights and no adapters are in this repository. The setup scripts can download them; that download is under Meta's terms, not under any licence from Roamora.

- [Llama 3.2 Community License](https://github.com/meta-llama/llama-models/blob/main/models/llama3_2/LICENSE)
- [Llama 3.2 Acceptable Use Policy](https://github.com/meta-llama/llama-models/blob/main/models/llama3_2/USE_POLICY.md)

Notice required by the licence for copies of the Llama materials:

> Llama 3.2 is licensed under the Llama 3.2 Community License, Copyright © Meta Platforms, Inc. All Rights Reserved.

## Data in this repository

| File | Source | Licence |
|---|---|---|
| `backend/app/data/cldr_names.json` | Unicode CLDR 48.0: names of countries, currencies and languages | [Unicode License v3](backend/app/data/cldr_names.LICENSE.txt) |

No data files from OpenStreetMap, OpenWeather, Ticketmaster or a hotel provider are included.

## Packages

Packages are installed from PyPI and npm and are not copied into this repository. Each keeps its own licence.
According to their package data most are under MIT, BSD, ISC or Apache 2.0. These differ:

| Package | Licence | Used for |
|---|---|---|
| `psycopg`, `psycopg-binary` | LGPL 3.0 | PostgreSQL driver |
| `certifi` | MPL 2.0 | Certificates |
| `tqdm` | MPL 2.0 and MIT | Model environment |
| `typing_extensions`; parts of `greenlet` | PSF 2.0 | Backend |
| `regex` | Apache 2.0 and CNRI-Python | Model environment |
| `@img/sharp-libvips-*`; parts of `@img/sharp-win32-*` and `@img/sharp-wasm32` | LGPL 3.0 or later | Optional image library of Next.js |
| `caniuse-lite` | CC BY 4.0 | Browser data used by Next.js |

Whoever passes on a build that contains packages, for example a container image, must also pass on their licence texts and meet their terms.

## Data providers

Data is requested while the application runs, with the operator's own keys. Each operator needs their own agreement with these providers.

| Provider | Credit and terms |
|---|---|
| OpenWeather | Weather data provided by [OpenWeather](https://openweathermap.org/). Self-service plans: Open Database License (ODbL). The app shows the credit with a link; the provider also asks for its logo, which is not included yet. [Provider's FAQ](https://openweathermap.org/faq) |
| OpenStreetMap, off by default | © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), ODbL 1.0. The [public Overpass server](https://dev.overpass-api.de/overpass-doc/en/preface/commons.html) is not meant as the backend of a public app. Maps use tiles from openstreetmap.org and, if switched on, the Nominatim place search; the credit is shown on every map |
| Wikimedia Commons pictures | Not included in this repository, except two visible in the README screenshots and credited there. Loaded while the app runs; each has its own free licence. The app shows author, licence and a link to the file page |
| Ticketmaster | Event data from Ticketmaster, under its [terms of use](https://developer.ticketmaster.com/support/terms-of-use/). They forbid earning revenue from the API and storing event content longer than needed, and they require a privacy notice. Roamora has **no** commercial agreement with Ticketmaster, so events are off outside development until the operator confirms the permission |
| `booking-com15` on RapidAPI, off by default | Offered by a third party. Its data terms have not been verified |

Names and trademarks belong to their owners.
