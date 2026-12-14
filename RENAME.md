# Area names

The areas are named as in the planner's input files: `Ward`, `Clinic`, `FollowUp`,
`Reassessment`, `Satellite`, `OnCall`, `NightDuty`, `DayDuty`, `Meeting`, `OralTherapy`,
`PreTherapy1`, `PreTherapy2`. The other values of the dimensions (centers, contracts,
pathologies) and the ids of the physicians are lowercase. Nothing in the records of a session
is renamed after the run: the rules, data and log are as the system wrote them.

Both sessions (October and November) were run on 14 December 2026 and follow this. The
earlier runs of 10-12 December 2026, whose records were renamed after the run to lowercase
snake_case areas (`ward`, `clinic`, `follow_up`, `day_duty`, `pre_therapy_1`, ...), are in git
history only.
