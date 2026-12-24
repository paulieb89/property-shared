# Refreshing the ONS area rent file

`area_rent` and `area_yield` read `property_core/data/ons_pipr.json`. The server
never contacts ONS, so the figures are as fresh as that file. ONS publishes the
Price Index of Private Rents once a month, usually in the third week. Results
from a file more than 45 days past its publication date carry a warning.

A refresh changes one data file. It needs a pull request and, to reach callers,
a release, which is the owner's decision.

## Steps

1. Open the dataset page and note the newest release and its date:
   <https://www.ons.gov.uk/economy/inflationandpriceindices/datasets/priceindexofprivaterentsukmonthlypricestatistics>
2. Download that release's workbook (about 19 MB).
3. Build the file. The release date is on the workbook's cover sheet.

   ```bash
   uv run --with openpyxl python -m tools.ons_pipr.build \
     --workbook priceindexofprivaterentsukmonthlypricestatistics.xlsx \
     --published 2027-01-20 \
     --source-url "<the URL you downloaded it from>"
   ```

   The builder keeps the latest month only. It refuses, and writes nothing, if
   the table's columns have changed, the latest month has no United Kingdom
   row, or the latest month covers under 90% of the areas in the workbook.
4. Run `./scripts/validate.sh`. `tests/test_area_rent.py` checks the packaged
   file's shape and plausible ranges.
5. Look at the diff: the period should move on one month and rents should move
   by a few pounds. Anything larger deserves a look before it is merged.

## What the file is

One record per ONS area for the latest month: local authorities in England and
Wales, broad rental market areas in Scotland, the English regions, the four
countries, Great Britain and the UK. Each has the average monthly rent in
pounds for all homes, by bedrooms and by property type, and the annual change.
Northern Ireland's latest two months are not published, so its rent is null.

## Licence

Open Government Licence v3.0. Responses carry "Source: Office for National
Statistics licensed under the Open Government Licence v.3.0." ONS labels these
figures official statistics in development.
