Answers of the Sockseek 3.1.0 daemon's job API, recorded in mock mode by `tools/daemon_check.py --mock ... --record ...`
(one peer, `local`; three short test files), as `v3/` for 3.0.6. The answers have the same shape as 3.0.6's.

Findings:
- `options.downloadSettings` is a list of operations, `{"operations": [{"path": "Search.NecessaryCond.LengthTolerance",
  "value": 3}]}`, with the C# names of the settings as paths (case-sensitive). A body without `operations` answers 500,
  an unknown path or a value out of range 400. 3.0.6 ignores `operations`, and 3.1 the nested patches, so Echolot sends
  both (`soulseek.wire`).
- A required length tolerance is off by default (3.0.6: 3 s). A query length of 0 means 0 s in both versions: a query
  for any length leaves `length` out.
- A search without results tries other artists on its own (`Search.FallbackLevel`, default 2; `DesperateSearch` is
  level 3). Echolot sends 0, or 3 when it searches desperately.
- As in 3.0.6, a job can answer 404 right after it was submitted, and a Manual song job stays `AwaitingSelection`
  after a cancel.
- The image has to be published untrimmed (`-p:PublishTrimmed=false`): the settings are bound by reflection.
