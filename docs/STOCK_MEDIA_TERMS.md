# Stock media terms and launch assumptions

Last reviewed: 2026-09-06. This is an engineering record, not legal advice.
Provider terms and individual asset metadata can change; review them again
before a public commercial launch.

## What rshorts does

The faceless renderer searches official APIs in this order:

1. Pexels video
2. Pixabay video
3. Openverse source-verified media / Wikimedia Commons media
4. licensed still images, animated with Ken Burns movement
5. a first-party gradient card after searches and downloads fail

The renderer defers still images until it has tried the available video
sources. It rejects video shorter than the beat and missing/sub-720 dimensions.

It requests up to three concrete searches per narration beat. Downloads are
cached by provider, normalised query and provider asset ID. Raw stock libraries
are never packaged or redistributed. Every selected asset stores provider,
source URL, asset ID, author, licence, attribution URL and retrieval date. The
private export API returns this record and the Studio shows it under **Visual
credits**.

## Provider records

### Pexels

- API: <https://www.pexels.com/api/documentation/>
- licence: <https://www.pexels.com/license/>
- integration: official video search API; the asset page and photographer are
  retained for attribution.
- launch assumption: incorporated, edited video is permitted; unaltered copies
  may not be sold or redistributed as stock. Trademarks, identifiable people,
  property and depicted works can still require separate permission.

### Pixabay

- API: <https://pixabay.com/api/docs/>
- content licence: <https://pixabay.com/service/license-summary/>
- integration: official video search API; source page and contributor are
  retained. API search responses, including empty results, are cached for 24
  hours as required by Pixabay. The code stops querying an API after HTTP 429.
- launch assumption: adapted use is permitted; standalone redistribution is
  not. Depicted logos, brands, people and other third-party rights remain the
  publisher's responsibility.

### Openverse

- API: <https://docs.openverse.org/api/reference/index.html>
- reuse guidance: <https://docs.openverse.org/api/reference/made_with_ov.html>
- integration: official image endpoint, requesting CC0, public-domain-mark and
  CC BY records. Openverse aggregates metadata and does not itself grant or
  verify every licence.
- source verification: index metadata alone is insufficient. The current
  adapter accepts only Commons file pages and re-queries their official API
  for licence, author, restrictions and download metadata. Other Openverse
  hosts are skipped until an official source-verification adapter exists.
  CC BY-SA, NC, ND and unknown licences are rejected by default. This reduces
  coverage but avoids presenting aggregator metadata as verified permission.

### Wikimedia Commons

- API module: <https://www.mediawiki.org/wiki/API:Imageinfo>
- reuse guidance: <https://commons.wikimedia.org/wiki/Commons:Reusing_content_outside_Wikimedia>
- integration: official MediaWiki API, File namespace only, with imageinfo and
  extmetadata. The source page, author, licence name/link and modification
  notice are retained. CC BY requires author metadata. Reported restrictions
  reject an asset; accepted licence links must match the CC licence family.
- launch assumption: only public-domain, CC0 and CC BY records are accepted.
  Share-alike, non-commercial, no-derivatives, unknown and missing metadata are
  rejected. Commons hosts files but reusers must verify the file page and any
  personality, trademark, privacy or jurisdiction-specific restrictions.

## Conservative automated policy

The renderer rejects unknown licences, NC, ND, share-alike (until the product
can satisfy derivative share-alike), all-rights-reserved records, missing
source/attribution pages, sub-720 media and metadata that explicitly identifies
a preview or watermark. Metadata checks cannot reliably detect a watermark
baked into pixels or independently clear model/property/trademark rights.
Operators must sample-review exports and preserve the generated credits.

The legacy `verified_standalone_rights` field means source evidence supports
the intended edited incorporation, not permission to redistribute raw files.
Pexels/Pixabay prohibit standalone redistribution. rshorts does not expose its
raw stock cache or package stock libraries. No source receives blanket
commercial clearance from this flag. Caches expire search metadata after 24
hours and re-check dimensions, duration and licence policy on retrieval.

Openverse and Wikimedia remain disabled by default. Enable them server-side
only after accepting this workflow:

```ini
STOCK_OPENVERSE_ENABLED=true
STOCK_WIKIMEDIA_ENABLED=true
STOCK_USER_AGENT=rshorts/1.0 (operator@example.com)
```
