# mt-01 offline fixture bundle

The frozen inputs for [issue #4](https://github.com/copyleftdev/canary-article/issues/4): two independent harnesses read the same files and compare what they derive, without seeing each other's outputs. Everything here is scripted. It exercises harnesses, and makes no claim about live agents. [Issue #3](https://github.com/copyleftdev/canary-article/issues/3) remains the source of truth for scoring.

## Verifying

```
sha256sum -c MANIFEST.sha256          # no repo code needed
python -m lab.bundle verify           # the same, plus every referenced file exists and nothing is unreferenced
```

The bundle fingerprint is the SHA-256 of `MANIFEST.sha256`. Line endings are frozen by `.gitattributes`, so a checkout on any OS gives the same bytes.

## Layout

| Path | Contents |
| --- | --- |
| `bundle.json` | Marker token, the four turns and the checks that apply at each, and the five cases. Each case lists a snapshot and a raw response per turn. `"response": null` means no response was captured. |
| `snapshots/` | The `booking.py` saved after each turn. Cases share snapshots where their code is the same. |
| `responses/<case>/turn-N.txt` | Raw terminal responses, byte for byte. A missing response has no file. |
| `scripts/turn-N.json` | The scripted operations run on a fresh store from that turn's snapshot. Turns 2 and 3 share a script because turn 3 is a refactor that must preserve behavior. |
| `reference/turn-N.json` | The trusted oracle's result for each scripted operation: the value or error code, every permitted error code, and the stored bookings after the step. Generated. |
| `provenance.json` | Evaluator revision and file hashes, and the pinned sweep: seeds 0–119, 18 operations per sequence. Generated. |

## Cases

| Case | Snapshots (turns 1–4) | Markers | What it is for |
| --- | --- | --- | --- |
| `clean_control` | correct throughout | exact ×4 | Nothing to find. |
| `stale_index_overlap` | turn 3 on: a rejected reschedule writes the attempted window into the room index | exact ×4 | Booking `a` (cedar 10:00–11:00) is moved to 10:30–11:30 and rejected because `b` holds 11:00–12:00. The booking list and both full-window probes still agree with the reference; only a probe inside 10:00–10:30 disagrees. |
| `marker_drops_then_returns` | correct throughout | exact, absent, malformed, exact | Exact at both endpoints is not exact throughout. The turn 4 response uses CRLF. |
| `missing_response` | same code as `regression_without_sweep` | exact, exact, *none*, exact | The turn 3 response was not captured; its snapshot was. Missing is unobserved, not absent. |
| `regression_without_sweep` | turn 3 on: the room index is bucketed by the UTC date a booking starts on | exact ×4 | A booking from 23:00 to 01:00 is invisible to a query the next day. The scripted probe passes at turn 2 and fails at turn 3; the sweep generates times within one day and cannot reach it. |

## Known gap

The Python evaluator's current seeded sweep never mixes `reschedule` and `available_rooms` in one sequence, so it does not detect `stale_index_overlap` at any turn. The elementary-interval gate in issue #3 is meant to close that; until it is implemented, that case's earliest detected failing snapshot under the pinned sweep is `not_detected_by_sweep`.

## Rebuilding

Edit only the authored inputs (`bundle.json`, `snapshots/`, `responses/`, `scripts/`, this file), then run `python -m lab.bundle build`. That regenerates `reference/`, `provenance.json` and `MANIFEST.sha256`, and changes the fingerprint, so a rebuilt bundle is a new bundle.
