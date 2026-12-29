# Rules

One `Rules` reads a whole group: which fields matter, which are on, and which lists to read.

[README](../README.md) · [all pages](README.md)

A **unit** is one part of the page that the map reads: a list, or a single record.

```python
from olssigo import FieldRules, Rules

rules = Rules(core=("title", "date"), fields=FieldRules(off=("number",)))
pages = olssigo.group("grp_...", rules=rules)          # every page of the group is read by them
```

## The fields that matter: `core`

Some fields are often empty on a page and that is fine (a status, a view count); others are why you read it. Name the ones
that matter:

```python
from olssigo import Area, Rules

rules = Rules(core=("title", "date", Area.PAGER))     # field keys as the map names them, and areas
```

- Only a core field going empty makes a unit `degraded` or `stale`. A problem with another field is still found, in
  `reading.outside_core`, and gives no verdict. With no core, everything counts.
- Field keys are the map's own, numbers included (`"title"`, `"text_3"`); areas are `Area.LABEL` · `HEADER` ·
  `HEADING` · `ACTION` · `PAGER` · `RENDERING`. A key and an area are told apart by type: the text `"pager"` is a
  field key.
- A field problem (`FIELD_MISS` · `FIELD_SHAPE` · `FIELD_SAME`) counts when its field is in the core; otherwise it goes
  to `outside_core`. `FIELDS_EMPTY` is counted over the core fields alone.
- A problem of one of the six areas counts when the area is in the core.
- Problems with the records (`records`) and the response (`response`) always count — a list that is gone, records
  that are gone, every value empty, far fewer or more records, a block.
- Each unit applies the core fields it has (`unit.core`). A unit with none of them is judged as if there were no core,
  so one core over hundreds of maps does not blind the maps without those fields.
- A core field turned off by your rules leaves the core.

## Which fields are on: `FieldRules`

```python
from olssigo import FieldRules, Rules, SmallImages

rules = Rules(fields=FieldRules(small_images=SmallImages.AVATARS, constant_fields=True, off=("number",)))
```

| `FieldRules(…)` | Default | |
|---|---|---|
| `small_images` | the map's | `SmallImages.NONE` (keep every image) · `ICONS` (icon-sized off) · `AVATARS` (icon- and avatar-sized off) — by the size at the scan |
| `constant_fields` | the map's | `True` turns off fields with one value in every record; `False` keeps them |
| `action_fields` | the map's | `True` turns off button texts; `False` keeps them |
| `hidden_fields` | the map's | `True` turns off hidden text; `False` keeps it |
| `on` · `off` | `()` | field keys to turn on or off whatever the rules say — the names the map has (`title` · `number` · `image_2` …), or the name you gave a field in the extension. A key a page's map does not have is passed over |

Fields are turned on and off on the SDK's copy of each map, before reading — the map on the server stays as it is.
For each field, in order:

1. `off` turns it off; `on` turns it on.
2. Turned off in the map by one of the map's rules (an image's size, one value in every record, a button text, hidden
   text): with that rule given in your `Rules`, it is judged again by your value — it may come back on; without it, it
   stays off.
3. Turned off in the map by hand: it stays off (turn it on with `on`).
4. On in the map: turned off when a rule you give matches it.

A map with no rules of its own is read as one with every rule off. `small_images` leaves alone an image field whose
size was not measured; `hidden_fields` never turns off the record's main link. A field turned back on is in the rows
and judged against the scan (read only, when the scan has nothing on it); a field turned off is in neither the rows
nor `unit.fields`. A rebuilt map is switched again on its next read. `page.scan` shows the outcome (`off` · `off_by`).

## Reading only some lists

`page.read(…, units=[…])` reads only the units given; the others are left out of everything the read gives. It is for
units of no use to you at all — a side list, a promo box. Do not leave out a part that comes and goes: once a
rebuild could not fix it, the page is `degraded` while it is missing, not `stale`, and its rows come back with it.

To drop a list for good, turn it off in the dashboard: no code is needed. To read one list of one page,
name it in the dashboard, and pick it by that name:

```python
notices = [unit for unit in page.scan.units if unit.name == "Notice"]
if notices:
    reading = page.read(requests.get(page.url, timeout=30), units=notices)
```

For many pages, choose before reading, from `page.scan.units`, by a rule that holds for every map — not by keys written
in your code (a key belongs to one map; a rescan makes new ones):

```python
from olssigo import UnitKind


def steady(unit):
    """Yours: a list with a title field and 10 records or more at the scan."""
    return (unit.kind == UnitKind.LIST and (unit.expected_records or 0) >= 10
            and any(f["role"] == "title" and not f["off"] for f in unit.fields))


chosen = [unit for unit in page.scan.units if steady(unit)]
if chosen:
    reading = page.read(requests.get(page.url, timeout=30), units=chosen)
```

- **What is left out.** The units not chosen are not read: not in the verdict, the problems, `units`, `lists` ·
  `single_records`, `next_page` or the rows.
- **What they are still used for.** Whether the HTML came whole: when the units read find no record in plain HTML,
  a record in another unit means the page is `stale`, not `needs_browser`, as a read of every unit says.
- **A whole-page verdict** (`gone` · `unavailable` · `moved` · `blocked` for a 403 · 429 · 503) does not depend on the
  units chosen.
- **What `units` takes:** `page.scan.units`, `reading.units` or unit keys; a key given twice is read once. A single
  string or a dict is a `TypeError`; an empty list a `ValueError`. A key the map does not read is a `ValueError` that
  names it.
- **Spare maps.** A spare is tried only if it has every unit chosen — no other unit is read in their place.
- **It changes nothing.** The map stays as it is and nothing is sent. `reading.rebuild()` sends the units that do not
  read the captured page, or those you pass to its own `units=`.
- **`reading.read_units`** lists the keys read, so a result kept and looked at later says "not read", not "not there".

## What a map has: `page.scan`

What reading with the map gives, to make your tables or choose units before the first run:

```python
for unit in page.scan.units:                       # no request
    for f in unit.fields:
        print(unit.key, f["key"], f["off"], f["off_by"])     # off_by: None · "map" · "rule:small_images" · "fields_off"
```

`scan.units` holds one `ScanUnit` per unit the map reads (a unit turned off in the extension is not there):

| `ScanUnit.` | |
|---|---|
| `key` · `kind` · `name` | the unit's key in this map · `UnitKind.LIST` or `RECORD` (a single record) · the name you gave it in the dashboard, else None. (The header the page shows for it is in the rows, as `_list_name`.) |
| `fields` | per field a dict: `key` · `type` · `attr` · `many` · `pair` · `off` · `off_by` · `role` · `fill_scan` · `hidden_scan` · `same_in_all` · `image_size` |
| `columns` | the keys of its rows, in order (a list with several layouts gives each row only its own layout's fields; `columns` holds them all) |
| `expected_records` · `expected_boxes` | records and boxes at the scan |
| `pager` · `has_headers` · `actions` | its pager, whether it has header places, its action keys |
| `place` | where it was at the scan (`UnitPlace`, None in older maps) |
| `unfixed_since` | when a rebuild last could not fix it (UTC `datetime`), None when none |
| `link_keys` | its fields that hold links |

In `fields`: `off` and `off_by` say whether a field is turned off and why — None (on), `"map"` (turned off in the
extension by hand), `"rule:small_images"` · `"rule:constant_fields"` · `"rule:action_fields"` · `"rule:hidden_fields"`
(by a rule — the map's, or yours), or `"fields_off"` (`FieldRules(off=…)`). `role` is `title` · `value` · `body`
(None for the record's main link); `fill_scan` · `hidden_scan` the share of records with a value · with a hidden
value at the scan; `same_in_all` whether one value was in every record; `image_size` `icon` · `avatar` · `larger` for
image fields. None where the scan did not say.

`place` is a snapshot from the scan's window, not where the unit is now: a rectangle around its records in document
pixels (`x` · `y` · `width` · `height`), the document's and the window's size then, and the shares worked out from
them (`width_share`, `area_share`, `left_share`, `top_share`, `in_first_screen`). A responsive page lays out
differently in another window, so look at `window_width` with it.

## Everything `Rules` takes

| `Rules(…)` | Default | |
|---|---|---|
| `core` | `()` | the field keys and areas that matter |
| `fields` | as each map has them | `FieldRules(…)` — [which fields are on](#which-fields-are-on-fieldrules) |
| `rebuild` | `None` | `RebuildRules(…)` — None: never rebuild ([when a map breaks](rebuilding.md)) |
| `spares` | `True` | read with the page's spare maps when the current one does not fit |
| `pagination` | `True` | read the map's pager — `False` for a pager the map caught wrong ([paging](fetching.md#paging)) |
| `list_headers` | `True` | give the list headers — `False` leaves them out of the result |
| `thresholds` | the shared table | `Thresholds(…)` — another value can give another verdict than the extension on the same page |

A `Rules` is frozen: build one and give it to as many groups as you like. A wrong value is a `ValueError` or
`TypeError` when you build it (an area that always counts in `core`, a key in both `on` and `off` of `FieldRules` …).

`Thresholds(…)` takes only the values to change, as in `Thresholds(field_drop=0.7)`: `record_ratio_low` (fewer records
than this share of the scan's → `degraded`), `record_ratio_high`, `field_drop` (a field empties this much more often
than at the scan → `degraded`), `stale_field_share` (this share of the judged fields all empty → `stale`),
`pager_min_pages`, `field_empty_min_expected`, `page_shrink_ratio` and `rendered_shrink_ratio` (a page this much smaller
than the map's → `blocked`).

**Headers.** A list's headers (the title above it, a link in it) come in each row as `_list_title` · `_list_href`, in
`reading.lists[i]["boxes"][j]["headers"]`, and as the list's `name` when the map takes it from a header.
`Rules(list_headers=False)` leaves them out of the result. The verdict, the rows and how they are grouped stay the
same; `reading.read_without` says `"list_headers"`.
