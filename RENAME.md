# Area names

The values of the dimensions are lowercase snake_case, like the other dimensions (centers,
contracts, pathologies) and the ids of the physicians; CamelCase is left to the sorts of the
language (`Doctor`, `Activity`) and to the weekdays (`Mon`, `Wed`). The areas, in CamelCase
until v0.3.0a1, were renamed on 2026-12-12:

| Before | After |
|---|---|
| `Ward` | `ward` |
| `Clinic` | `clinic` |
| `FollowUp` | `follow_up` |
| `Reassessment` | `reassessment` |
| `Satellite` | `satellite` |
| `OnCall` | `on_call` |
| `NightDuty` | `night_duty` |
| `DayDuty` | `day_duty` |
| `Meeting` | `meeting` |
| `OralTherapy` | `oral_therapy` |
| `PreTherapy1` | `pre_therapy_1` |
| `PreTherapy2` | `pre_therapy_2` |

The input files of the sessions (`session-n/input/`) use the new names.

The records of the sessions (`session-n/conversation.json`, the whole `workspace/`: data,
rules, proposals, packages, `log.jsonl`) were renamed after the run, with the same table, so
that they read like the new runs; the originals are in git history and at the tag v0.3.0a0.
Only the values were renamed: CamelCase names everywhere, and the plain words (Ward, Clinic,
Satellite, Meeting, Reassessment) where they stand for a value (in RRL, in data, in the
descriptions of activities and in the bindings the tools print). Where they are natural
language, in rule names (`@name("Nestor does every Satellite activity …")`) and in the
messages of the planner and the assistant ("the Ward has only 1 doctor"), they were left as
they were: 114 occurrences. The rules and their texts in the log still type-check, the
rosters have the same costs and violations, and the scripts give the same numbers.
