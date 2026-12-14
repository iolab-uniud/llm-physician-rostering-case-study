# RRL: a guide for writing rules

What the assistant needs to write rules with `propose_rules`. The reference is `spec/rrl-0.3.md` (data
formats, semantics, the solver); this guide keeps only what writing a rule needs. After it come the
prelude, and the macros and sets of this unit.

## What you write

`propose_rules` takes RRL blocks: `rules { … }`, `sets { … }`, `exceptions { … }`, `macro …`. Not
`objective` (a priority is set with `set_rule_priority` and `set_priority_levels`) and not `@status`
or `@validity` (the workspace keeps them).

```rrl
rules {
  @name("If possible, Medea does not work on Mondays")
  @rationale("Her request for November.")
  soft month.pref.medea_no_monday :
    forall x: Day | x.weekday = Mon : not present(medea, x, Activity)
}
```

- Every rule has an id and a `@name("…")`: a sentence in the planner's language that says what the
  rule asks, as they would say it. `@rationale("…")` says why, when they told you.
- Ids are words of letters, digits and `_`, joined by dots; no hyphens. By custom: `month.<kind>.<what>`
  for the period (`month.ban.nestor_ithaca_thu`, `month.pref.…`, `month.req.…`), `unit.<topic>.<what>`
  for the whole unit. A rule written with the id of an existing one replaces it.
- `strict`, `hard` or `soft`: `hard` is mandatory (a conflict can relax it, and the diagnosis names
  it); `soft` is a preference, with a cost when broken and a priority level; `strict` is a law of the
  problem (never relaxed): leave it to the unit's own rules.
- Parameters: `hard work.rest(R = 11h) : …` names a constant used in the body.
- `//` starts a comment.

## The data

| Type | Values | Attributes |
|---|---|---|
| `Doctor` | the doctors, by id (`medea`) | `name`; each dimension as a **set** of values (`d.area`, `d.contract`, `d.center`, `d.pathology`) |
| `Activity` | the activities, by id (`ward_23`) | each dimension, **one** value or `none` (`a.area`, `a.center`); `day`, `end_day`, `week`, `weekday`, `start`, `end` (instants), `start_time` (a time), `optional`, `occupies`; the numeric attributes (`min`, `max`, `desired`) |
| `Day` | the days of the month, 1 … n | `number`, `week`, `weekday`, `working`, `start`, `end` |
| `Week`, `Weekday` | ISO weeks; `Mon` … `Sun` | |
| a dimension (`area`, `center`, …) | its values | |
| a table (`unavailability`, `fixed`, `previous`, …) | its rows | its columns; a `Doctor` or `Activity` column goes on to its attributes (`f.activity.day`) |

- `data_overview` lists the dimensions with their values, the doctors and the tables of the period
  with their columns: use the names as they are there.
- Dimensions are trees: `a.area in clinic` holds for `clinic` and its children (`clinic/delta`),
  `a.area = clinic` only for `clinic`. On a doctor `in` holds if one of their values falls in it.
  `d.pathology in a.pathology`: the doctor has the activity's pathology (or a more specific one).
- `none` is a value: an activity with no value in a dimension has `none` there, and it compares
  like any other value. `a.pathology = b.pathology` also holds when both have none;
  `a.pathology != mel` holds when it has none; `none` is under no value, so `a.pathology in mel` is
  false. To leave out the activities without a value, say so: `a.pathology != none and …`.
- A day is not a number: `a.day.number = 23`, not `a.day = 23`; `a.day = b.day` compares two days.
- Literals: integers `3`; times `08:30`; durations `11h`, `30m`, `1h30m`; instants from the data
  (`a.start`, `u.from`) and arithmetic on them (`a.start + 2h`); paths `clinic/delta`; strings `"…"`.
- Arithmetic: `Instant - Instant` is a duration, `Day + 1` a day, `/` gives a real (use `ceil`,
  `floor`, `round`).
- `unavailability` (doctor, from, to, reason) holds the absences; a whole day is `08:00–20:00`.
  `previous` (doctor, activity) is the approved roster, the reference to change little from it.

## Formulas

- `and`, `or`, `not`, `->` (implication); comparisons `= != < <= > >=`, chained: `1 <= t <= 3`.
- `forall x: T | guard : body`, `exists x in S | guard : body`; several bindings at once:
  `forall d: Doctor, w: Week : …`.
- `t in S`, `t not in S`; `a overlaps x .. y` (the activity meets the interval `[x, y)`). Activities
  are half-open too, `[start, end)`: one that ends at 14:00 does not overlap one that starts then.
- Aggregates: `count{ a: Activity | φ }`, `sum{ x in S | φ : t }`, and `min`, `max`, `range`
  (max − min), `mad` (mean absolute deviation) over a term. Over an empty set `count`, `sum`,
  `range` and `mad` are 0; `min` and `max` are infinite, an error if they end up in a cost: guard
  them (`count{…} > 0 -> …`).
- Sets: a type, a table, a named set, `{ Mon, Tue }`, `{ a: Activity | φ }`, `{ t for x in S | φ }`,
  `S union T`.
- Primitives: `assigned(d, a)` (the only decision: d does a); `absent(d, a)` (an absence of d meets
  a); `absent_all_day(d, x)`; `next_day(x, y)`; `compatible(a, b)`. The rest is in the prelude:
  `staffing(a)`, `present(d, x, A)`, `assignments(d, A)`, `open(a)`, `free_day(…)`, …

**The leading `forall`s are the rule's instances**: one constraint per binding, and for a soft rule
one cost per broken instance. Write them so that one instance is one thing the planner would count
("per Monday worked", "per doctor and week").

**Restrictions** (the type checker says so if broken):
1. a guard `| φ` of a quantifier and a set comprehension cannot depend on `assigned` (the condition
   of an aggregate can: it is what is counted);
2. an aggregate inside an aggregate only in a soft rule;
3. `minimize t` only in a soft rule, after the leading `forall`s;
4. no recursion between macros or sets.

## Costs of a soft rule

- A formula costs 1 per instance that is false.
- A comparison costs the deviation: `count{…} <= 2` costs 3 for a count of 5; `2 <= t <= 4` costs
  how far t is outside.
- `minimize t` costs t: `minimize range{ d: Doctor | … : count{ a: Activity | … and assigned(d, a) } }`
  spreads a load evenly.
- Then the priority level (lexicographic: a higher level wins over any amount of a lower one),
  asked of the planner. Within a level the weight is 1.

## Macros and standard rules

The prelude's macros say the common cases; prefer them to the formula they stand for:
`forbid(S, A)` (no doctor of S does an activity of A), `require(S, A)` (every doctor of S does every
activity of A, except over their absences), `avoid(S, A)` and `prefer(S, A)` (soft),
`reserve(S, A)`, `work_blocks(S, R, B)` (shifts of at most B, with a rest R), `not_isolated(…)`. A
set argument takes an id (`medea`), a list (`{ medea, jason }`), a named set or a comprehension:

```rrl
rules {
  @name("Nestor never works at Ithaca on Thursdays")
  hard month.ban.nestor_ithaca_thu :
    forbid(nestor, { a: Activity | a.center in ithaca and a.weekday = Thu })
}
```

Two standard rules always hold and are not written again: no two overlapping activities for the
same doctor (`std.no_overlap`, except `compatible` pairs) and eligibility (`std.eligibility`: a
doctor does an activity only with its center, area and pathology among their values). A doctor who
may do an activity they are not labelled for is a change of the data (their labels), not a rule.

## Exceptions and named sets

```rrl
exceptions {
  except exc.fair.november on unit.fair.clinic_fixed_term
    exempt Doctor in { castor } because "on a course most of November"
}
sets {
  set openings : Activity = { a: Activity | a.area in { pre_therapy_1, pre_therapy_2 } and a.start_time = 08:00 }
}
```

- An exception takes some values out of a rule (`exempt T in S`), with a reason (`because`,
  mandatory). It is for the period. There is no override: a different value for some is another
  rule.
- A named set is static (no `assigned`) and is worth it only when reused.

## More examples

```rrl
rules {
  @name("Nestor does every satellite activity at Ithaca on Mon, Tue and Fri")
  hard month.req.nestor_satellite :
    forall a: Activity | a.area in satellite and a.center in ithaca
        and a.weekday in { Mon, Tue, Fri } and not absent(nestor, a) :
      assigned(nestor, a)

  @name("If possible, every activity has its preferred number of doctors")
  soft unit.coverage.desired :
    forall a: Activity | not a.optional : staffing(a) = a.desired

  @name("If possible, keep the assignments of the approved roster")
  soft unit.stability.kept : forall p in previous : assigned(p.doctor, p.activity)
}
```
