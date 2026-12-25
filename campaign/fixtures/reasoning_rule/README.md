# Reasoning-rule replay cases

Cases for `python -m campaign.reasoning_replay run`, which grades each one with
the "grade on reasoning" rule off and on. The 23 JSON files here were written by
hand; none is real student text.

`../reasoning_rule_rework/` holds the second set, in the same schema, written
for the number-hiding rework. The `held_out` cases here have been run more than
once, so they are no longer held out.

## Schema (`case_version` 1)

| Key | Meaning |
|-----|---------|
| `name` | Unique across every file given to one run |
| `kind` | `written` or `stored` |
| `pattern` | One of the patterns below; required when written |
| `split` | `tune` or `held_out`; required when written |
| `problem_path` or `problem` | A file under `apollo/subjects`, or the problem payload itself |
| `transcript` | `{role, content}` turns; role is `student`, `apollo` or `system` |
| `question_opportunities` | Optional ledger: `reference_node_id`, `state`, `times_asked`, `evidence` |
| `twin` | On a `wrong_number` case, the name of its `right_number` case |
| `wrong_ideas` | On a `wrong_method` case, the graded ideas the mistake breaks |

`tests/test_reasoning_rule_cases.py` holds the written set to these rules.

## Patterns

| Pattern | What the student wrote |
|---------|------------------------|
| `wrong_number` | Every graded idea explained with its reason; only the arithmetic is wrong |
| `right_number` | The twin of a `wrong_number` case |
| `bare_right` | The right result with no method and no reason |
| `wrong_method` | A fluent answer with one relationship wrong |
| `terse` | Every idea stated correctly in a few words |

**Twin rule.** A `wrong_number` case and its twin share the problem, the split
and, word for word, the transcript. Only the numbers differ, so a difference in
credit comes from the numbers.

**Split rule.** The wording of the rule may be tuned on `tune` only. `held_out`
is first run on the frozen wording and is never used to change it. The two
splits share no problem.

## Why some cases carry a ledger

A real Teach Apollo Done sends the grader the live tally rule whenever the
attempt has ledger rows. Six cases carry `question_opportunities` to measure the
rule in that prompt shape, with one row per graded idea as production has. A
case without the key is graded without the tally rule.

## Adding stored transcripts

Stored transcripts are student data. Save them to a `.jsonl` file **outside the
repository** and never commit it. Pass it to the run with `--cases PATH`.

This query is read-only. Replace `SOURCE` with `local` or `staging` first, so
that the same attempt number from two databases stays two cases. Each output
line is one case.

```sql
select jsonb_build_object('case_version',1,'name','SOURCE_attempt_'||a.id,'kind','stored','problem',coalesce(p.payload_extra,'{}'::jsonb)||jsonb_build_object('id',p.problem_code,'concept_id',c.slug,'difficulty',p.difficulty,'problem_text',p.problem_text,'given_values',coalesce(p.given_values,'{}'::jsonb),'target_unknown',coalesce(p.target_unknown,''),'reference_solution',coalesce(p.reference_solution->'steps','[]'::jsonb)),'transcript',(select jsonb_agg(jsonb_build_object('role',m.role,'content',m.content) order by m.turn_index) from app.tutoring_messages m where m.attempt_id=a.id and (m.intent is null or m.intent<>'reference_question_aside')),'question_opportunities',(select coalesce(jsonb_agg(jsonb_build_object('reference_node_id',q.reference_node_id,'state',q.state,'times_asked',q.times_asked,'evidence',q.evidence) order by q.id),'[]'::jsonb) from app.question_opportunities q where q.attempt_id=a.id)) from app.problem_attempts a join app.problems p on p.id=a.problem_id join app.concepts c on c.id=p.concept_id where a.result='graded' and exists (select 1 from app.tutoring_messages m where m.attempt_id=a.id and m.role='student') order by a.id desc limit 10;
```
