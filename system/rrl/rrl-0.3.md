# RRL 0.3 — Rostering Rule Language

Reference specification of the textual language (Core plus prelude), as used in the sessions of this case study (EunomIA v0.3.0a1). The examples use the data of the case study (unit Epidaurus, `workspace/`).

RRL describes the rules of a monthly physician roster. A **problem** is made of:

- **data**: physicians, activities, calendar and tables, in YAML and CSV (§2);
- **rules**: RRL text, that is, formulas of the **Core** (§3–§7) and calls of **macros**, defined in the same grammar (§8); the **prelude** (`prelude.rrl`) holds the standard macros and rules shared by every problem;
- an **objective**: lexicographic priority levels for the soft rules (§7).

Rules are written once and hold for any month: the data change, the rules do not.

## 1. Pipeline

| Step | What it does |
|---|---|
| parser | text → syntax tree; errors with line and column |
| expansion | macros substituted, exceptions applied, simplification → Core |
| type checker | names resolved against the data, types, restrictions of the fragment, objective |
| evaluator | given a roster, the violated instances and the costs: **it is the reference semantics** |
| ASP backend | feasibility, diagnosis, optimization, checking of a roster |
| signals | before optimizing: conflicts, unreachable soft rules, static signals (§11) |

The ASP backend must give the same results as the evaluator (tested by comparing the two).

## 2. Data

An instance is a folder with `instance.yaml` and a CSV for physicians, activities and each table. Example: `workspace/periods/2026-10/data/` (abridged below).

```yaml
period: 2026-10
non_working_days: [3, 4, 10, 11, 17, 18, 24, 25, 31]
dimensions:
  contract: [staff, fixed_term, resident]
  center: [delphi, thebes, ithaca]
  area: [ward, clinic, follow_up, reassessment, satellite, on_call, night_duty, day_duty,
         meeting, oral_therapy, pre_therapy_2, pre_therapy_1]
  pathology: [alpha, beta, gamma, delta, epsilon, zeta, eta, theta, iota, kappa, omega]
  resource: [delphi_rooms, thebes_rooms]
compatible:
  area: [[ward, meeting], [ward, day_duty], [clinic, meeting], [clinic, day_duty]]
doctors: doctors.csv
activities: activities.csv
activity_attributes: { min: Int, max: Int, desired: Int }
tables:
  unavailability:
    file: unavailability.csv
    key: [doctor, from, reason]
    columns: { doctor: Doctor, from: Instant, to: Instant, reason: [AG, CO, CP, CS, F, FT, POST, PRE, UNI] }
```

- **Period and calendar.** `period` is a month (`YYYY-MM`); the days are `1 … n`. `non_working_days` lists the non-working days (holidays and weekends, explicitly).
- **Dimensions.** Named taxonomies: a list is one level, a nested map gives children (`pre_therapy_1: [opening]` gives `pre_therapy_1` and `pre_therapy_1/opening`). A value is written with its path (`pre_therapy_1/opening`); in the data the last name is enough if it is unique (`opening`). `resource` is the dimension of the occupied resources (clinic rooms).
- **`compatible`.** Per dimension, the pairs of values that may overlap in time for the same physician. A pair holds for the whole subtree of both values, in either order.
- **`doctors.csv`**: `id`, `name`, one column per dimension with **zero or more** values separated by spaces, optional `source`.
- **`activities.csv`**: `id`, `optional` (`true`: a candidate activity, open only if someone does it), `start`, `end`, one column per dimension with **one** value or empty (`none`), `occupies` (a value of `resource`) with `occ_start` and `occ_end`, one column for each attribute of `activity_attributes`, optional `name` and `source`. One activity per row: no generators.
- **`activity_attributes`**: numeric attributes of the activities, `name: Int`. In this unit they are the coverage (`min`, `max`, `desired`). An empty cell is an error; the name cannot be a predefined attribute (§4) or a dimension.
- **Instants**: `<day>T<HH:MM>` (`3T08:00`), exact to the minute; day `n + 1` is allowed for activities that end after the period. Intervals are half-open, `[start, end)`.
- **Tables**: typed columns `Doctor`, `Activity`, `Instant`, `Int`, `Day`, the name of a dimension, or a list of values (an enumeration); `key` lists the columns that identify a row. An empty cell is an error.
- **`unavailability`** is the table from which the primitives `absent` and `absent_all_day` read the unavailabilities (columns `doctor`, `from`, `to`). Unavailabilities have a time of day: by convention a whole day is `08:00–20:00` and a morning `08:00–12:00`.

Loading stops at the first error, with file and line.

## 3. Lexicon and grammar

- **Identifiers**: `[A-Za-z][A-Za-z0-9_]*`. The ids of rules and sets are identifiers separated by `.` (`unit.coverage.bounds`). The hyphen does not appear in identifiers: `-` is only subtraction.
- **Literals**: integers (`3`), times of day (`08:30`), durations (`11h`, `30m`, `1h30m`), strings (`"…"`), paths (`pre_therapy_1/opening`), periods in annotations (`2026-10`).
- **Comments**: `// …` to the end of the line.
- **Keywords** are reserved only where the grammar expects them: `c.max` is an attribute, `min_rest` a name.

```
program    := ( macro | sets | rules | exceptions | objective )*

sets       := "sets" annotation* "{" ( annotation* "set" id ":" Type "=" set )* "}"
rules      := "rules" annotation* "{" rule* "}"
rule       := annotation* ("strict" | "hard" | "soft") id [ "(" p "=" term, … ")" ] ":" body
exceptions := "exceptions" annotation* "{" exception* "}"
exception  := "except" id "on" id, … "exempt" name "in" set "because" string
objective  := "objective" "levels" level, … "{" ( id level "weight" term penalty "origin" origin )* "}"
macro      := "macro" name "(" parameter, … ")" [ ":" Type ] [ "allows" enforcement, … ] ":=" body
annotation := "@" name [ "(" argument, … ")" ]

formula := formula "->" formula | formula "or" formula | formula "and" formula | "not" formula
         | ("forall" | "exists") bindings [ "|" formula ] ":" formula
         | term (op term)+                       op ∈ = != < <= > >=   (chain: lo <= t <= hi)
         | term "in" set | term "not" "in" set
         | term "overlaps" term ".." term
         | pred(args) | macro(args)

term    := literal | name | term.attribute | term (+ | - | * | /) term
         | agg "{" bindings [ "|" formula ] [ ":" term ] "}"        agg ∈ count sum min max range mad
         | function(args) | macro(args)

set     := Type | table | set id | "{" e, … "}"
         | "{" x [ ":" Type ] "|" formula "}"                       comprehension
         | "{" term "for" bindings [ "|" formula ] "}"              image
         | set ("∪" | "union") set

bindings := x, y: Type, … | x in set, …                             several bindings: product
body     := formula | "minimize" term
```

Precedence, from the weakest: `->` (right-associative), `or`, `and`, `not`, comparisons; among terms `∪`, then `+ -`, then `* /`.

Unicode synonyms, equivalent in every respect to the keywords: `→` and `⇒` for `->`, `∧` for `and`, `∨` for `or`, `¬` for `not`, `∀` for `forall`, `∃` for `exists`, `∈` for `in`, `∉` for `not in`, `≤ ≥ ≠` for `<= >= !=`, `∪` for `union`. When the system rewrites rules, it uses the ASCII form.

## 4. Types, names, attributes

| Type | Values | Attributes |
|---|---|---|
| `Doctor` | the physicians | `name`; each dimension, as a **set** of values (`d.area`) |
| `Activity` | the activities | each dimension, with **one** value or `none`; `day`, `end_day`, `week`, `weekday`, `start`, `end`, `start_time`, `optional`, `occupies`, `occ_start`, `occ_end`; the attributes of `activity_attributes` (`Int`) |
| `Day` | the days of the period | `number`, `week`, `weekday`, `working`, `start`, `end` |
| `Week` | ISO weeks intersected with the period | |
| `Weekday` | `Mon` … `Sun` | |
| a dimension (`area`, …) | its values, by path | |
| a table (`fixed`, …) | its rows | the columns; a `Doctor` or `Activity` column continues with its attributes (`f.activity.optional`) |
| `Int`, `Real`, `Bool`, `Time`, `Dur`, `Instant` | | |
| `set T` | finite sets of `T` | |

**Name resolution.** Depending on the context, a name becomes: a variable, a parameter of the rule, a named set, a table, a sort, a physician, an activity, a value of a dimension, a weekday, a value of an enumerated column, `none`. In `a.area in meeting` it is looked up among the values of `area`. An ambiguous or unknown name is an error.

**Arithmetic.** `Instant ± Dur → Instant`, `Instant − Instant → Dur`, `Dur ± Dur → Dur`, `Int × Dur → Dur`, `Day ± Int → Day`, `Day − Day → Int`, `Int ⊕ Int → Int`; `/` gives `Real`, and `ceil`, `floor`, `round` (to the nearest, ties away from zero) bring it back to `Int`; `abs` on `Int`. A `Real` appears only in static terms.

## 5. Formulas

- **Connectives**: the classical ones; `->` is implication.
- **Bounded quantifiers**: `forall x: T | φ : ψ`, `exists x in S | φ : ψ`. The domain is finite: a sort, a set, a table.
- **`in` on dimensions**. `a.area in pre_therapy_1` is true if the value is `pre_therapy_1` or one of its descendants. On a set-valued attribute (the physicians) it is true if at least one value falls in the subtree. A term can stand on the right: `d.pathology in a.pathology` is the match "the physician has an equal or more specific value". `a.center = none` checks that there is no value.
- **`none` is a value.** A dimension of an activity with no value is `none`, and `none` compares like any other value: `a.pathology = b.pathology` holds also when both are missing, `a.pathology != mel` holds when it is missing. `none` is under no value, so `a.pathology in mel` is false.
- **`t overlaps x .. y`**: the interval of t (an activity) intersects `[x, y)`.
- **Aggregates**. `count{ x | φ }` counts the bindings that make φ true; with `: t`, `sum`, `min`, `max`, `range` (max − min) and `mad` (mean absolute deviation) aggregate the term t. On an empty set `count`, `sum`, `range` and `mad` are 0; `max` and `min` are −∞ and +∞, and an infinite cost is an error of the evaluator.

### Primitives

| Name | Kind | Meaning |
|---|---|---|
| `assigned(d, a)` | **decision**, the only one | physician d does activity a |
| `absent(d, a)` | static | an unavailability of d overlaps a |
| `absent_all_day(d, x)` | static | an unavailability covers the whole day x |
| `next_day(x, y)` | static | y is the day after x |
| `compatible(a, b)` | static | a and b may overlap for the same physician (`compatible` in the data, on the subtree) |
| `ceil`, `floor`, `round`, `abs` | functions | |

Everything else (`open`, `present`, `free_day`, the working block, …) is in the prelude (§8).

## 6. Rules

```rrl
rules @status(active) @validity(2026-10) {
  @name("At most two meetings a week")
  hard meetings.weekly_cap :
    forall d: Doctor, w: Week :
      count{ a: Activity | a.area in meeting and a.week = w and assigned(d, a) } <= 2
}
```

**Enforcement.**

| | Meaning | In the diagnosis |
|---|---|---|
| `strict` | always holds: a law of the problem (eligibility, overlaps, certain absences) | never relaxed: the conflict is explained given the strict rules |
| `hard` | must hold | every instance can be relaxed: it appears in the conflicts |
| `soft` | has a cost when it does not hold (§7) | checked on its own with `unreachable` (§11) |

**Prefix.** The `forall`s at the head of the body form the prefix: each of their bindings is an **instance** of the rule, that is, a ground constraint (`unit.coverage.bounds[a=ward_23]`). Quantifiers under a connective or inside an aggregate are internal.

**Body.** A formula; in soft rules also `lo <= t <= hi` or `t op k` (cost: the deviation) and `minimize t`.

**Parameters.** `hard work.rest(R = 11h) : …`: constant values used in the body.

**Blocks and annotations.** A block declares `@status` and `@validity` once, and its rules do not redefine them. Before a rule: `@name("…")`, `@rationale("…")`, `@source("…")`, `@experimental`.

- `@status(active)`: the rule holds; `proposed`: written, awaiting approval; `disabled`: ignored. Only `active` rules enter the models.
- `@experimental`: the rule enters only on request (`include_experimental`).
- `@validity(2026-10)`: the period the rule refers to. It is metadata: the tools do not apply it; the problem of a month is composed by choosing the files.

**Restrictions of the fragment** (errors of the type checker):

1. the guards `| φ` of quantifiers and images, and comprehensions, do not depend on `assigned` (directly or through a macro); the condition of an aggregate does, it is what is counted;
2. no recursion among macros or among named sets;
3. an aggregate inside another aggregate only in soft rules;
4. `minimize` only in soft rules, at the end of the prefix, on a number or a duration;
5. no polarity restriction: a quantifier over `assigned` can stand under `not` or to the left of `->`.

## 7. Soft costs and objective

A soft instance costs: 0 or 1 if it is a formula (1 if false); the deviation `max(0, t − hi) + max(0, lo − t)` if it is a comparison of numbers; t if it is `minimize t`. The cost of a rule is the sum, over all its instances, of penalty(cost) × weight.

```rrl
objective levels service, personal_strong, fairness, personal {
  unit.coverage.desired                 service          weight 1  linear  origin elicited
  month.pref.andromache_only_ward       personal_strong  weight 1  linear  origin elicited
}
```

- **Lexicographic levels**: the first is the most important, and a higher level wins over any amount of a lower one. **There are no weights to tune**: within a level the weight is normally 1. Priorities are elicited with the planner.
- **Penalties**: `linear`, `indicator` (1 if the cost is positive), `quadratic`.
- **Weight**: a number, which may use the variables of the rule's prefix (`weight c.weight`).
- **Origin**: `manual`, `elicited`, `legacy`.
- Each active soft rule has exactly one entry.
- The rational costs of `mad` are exact: the backend multiplies the weights of the level by a common factor.

## 8. Macros and prelude

```rrl
macro forbid(S: set Doctor as d, A: set Activity as a) allows strict, hard :=
  forall d in S, a in A : not assigned(d, a)
```

- **Typed parameters.** A `set T` parameter accepts an id (`perseus` becomes `{perseus}`), a list, a named set or a comprehension. A value parameter accepts a term of its type (`Doctor`, `Day`, `Dur`, a dimension, …). A term macro declares the type of its result (`: Int`).
- **`as x`**: the name under which the variable appears in the rule's prefix; it is the interface for exceptions (§9). Two macros with the same name in the same rule are renamed in the call: `forbid(S as j, A)`.
- **`allows`**: the enforcements allowed for a rule that calls the macro at the head of its body.
- **Expansion**: substitution of the parameters without capture, then simplification (`forall d in {u.doctor}` becomes the substitution `d := u.doctor`). Called at the head of the body, a macro that begins with `forall` merges its prefix with the rule's.

### The macros of the prelude

| Macro | Meaning |
|---|---|
| `forbid(S, A)` | strict/hard: no physician of S does activities of A |
| `require(S, A)` | strict/hard: every physician of S does all the activities of A, except those that overlap one of their unavailabilities |
| `avoid(S, A)` | soft: every assignment of A to physicians of S costs |
| `prefer(S, A)` | soft: every assignment of S outside A costs |
| `reserve(S, A)` | soft: every assignment of A to physicians outside S costs |
| `staffing(a)` | number of physicians assigned to a |
| `open(a)` | a has at least one physician |
| `happens(a)` | a is mandatory or open |
| `assignments(d, A)` | number of activities of A done by d |
| `present(d, x, A)` | d does an activity of A on day x |
| `free_day(d, x, B, R)` | x is a working day and d has a free window of length B on it, with rest R on both sides |
| `adjacent_to_rest(d, x)` | x borders on a non-working day or a day of full absence |
| `busy_before(d, x, R)` | d has a commitment started before x and ended less than R before x |
| `block_start(d, a, R)` | a is assigned to d and opens a working block |
| `opens_between(d, x, y, R, B)` | a working block of d opens after x and by y |
| `work_blocks(S, R, B)` | strict/hard: every working block of the physicians of S lasts at most B |
| `same_shift(d, a, b, R, B)` | a and b are in the same working block of d |
| `not_isolated(S, A, W, R, B)` | strict/hard: an activity of A done by a physician of S has, in its working block, another activity of W of theirs |

**Chained working block.** The **commitments** of a physician are their assigned activities and their unavailabilities. Two commitments separated by less than the rest R are in the same working block, also by chaining; a block lasts at most B, from the start of the first commitment to the end of the last. The macros define it without recursion: a commitment **opens** a block if no earlier commitment ends less than R before it (`block_start`), and a block reaches from s to e if no block opens between them. R and B are written in the call (`work_blocks(S, 11h, 12h)`).

### Standard rules

The prelude holds a block `rules @status(active)` with the rules that hold in every problem, without rewriting them:

- `strict std.no_overlap`: two activities of the same physician do not overlap, unless they are a `compatible` pair;
- `strict std.eligibility`: a physician does an activity only if, on every dimension on which the activity has a value (`center`, `area`, `pathology`), they have an equal or more specific label. An exception is written by adding the label to the physician in the data.

## 9. Exceptions

```rrl
exceptions @validity(2026-10) {
  except exc.openings.october on fairness.openings
    exempt Doctor in { perseus, jason } because "exempt from the balancing in October"
}
```

- `exempt T in S` adds `x not in S` to the guard of the only variable of type T in the rule, in the prefix or internal. If there is more than one variable of type T, the variable is named (`exempt d in S`), with the name given by `as` in the macro.
- `because` is mandatory. An exception can hold for several rules (`on r1, r2`).
- There is no `override`: a different value for some physicians is written as another rule.

## 10. Named sets

```rrl
sets {
  set openings : Activity = { a | a.area in { pre_therapy_1, pre_therapy_2 } and a.start_time = 08:00 }
}
```

A named set is static (it does not depend on `assigned`) and is used wherever a set is used. It is introduced only for selectors used many times.

In a named set of type `Doctor` written as a list, an id that is not a physician of the period is removed, with the signal `missing-doctor` (§11). So a set of the unit holds also in the months when one of its physicians is not there. Elsewhere an unknown name is an error.

## 11. Signals before optimizing

Errors and signals say what, where and why. Signals are reported: they do not correct and do not block; the screening is done by people. Three families:

1. **Conflicts** of the strict and hard rules: minimal sets of incompatible instances (MUSes), disjoint, with their rules, physicians, activities and days; the corrections are the minimal sets of instances whose relaxation removes every conflict. Strict rules are never relaxed.
2. **Unreachable soft rules**: each soft rule that is a formula is checked on its own as if it were hard, with all the hard and strict rules. The signal gives the instances that cannot cost zero and a minimal set of hard instances that prevents it. `minimize` rules are not checked: an objective has no target. If the hard rules are in conflict it gives nothing: their conflicts come first.
3. **Static signals**: an empty named set; the physicians of a set who are not in the period (`missing-doctor`); a rule with no instances on the data; the instances excluded by `not absent(…)` in the guard of the prefix, as in `require`.

## 12. ASP backend

A single compiler translates the Core into a non-ground ASP program: the data are facts, the static part of the rules are ASP rules evaluated by gringo, and each subformula over `assigned` becomes an auxiliary atom. Four models:

- **feasibility**: is there a roster that respects the strict and hard rules?
- **diagnosis**: each hard instance is an assumption; a MUS is a conflict;
- **optimization**: the priorities change without grounding again; a staged driver, one level at a time;
- **checking**: a given roster, its violated instances and costs, for the equivalence with the evaluator.
