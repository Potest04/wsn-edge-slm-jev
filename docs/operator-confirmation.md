# Operator-confirmed live gateway

The gateway can now change its handling of a zone while Cooja is running. A structured instruction can be entered directly. A keyword or Qwen-assisted instruction first appears as a draft with a zone, action, and duration. An operator can approve, correct, or reject it. The model translates the note on a worker thread. The gateway continues receiving telemetry, and readings at or above 32 °C retain their immediate forwarding path.

## What changed across the project

| Experiment | Question and evidence |
|---|---|
| [First iteration](../output/pdf/first-iteration-report.pdf) | Tested seven policies on recorded Contiki-NG/Cooja traces. Fixed aggregation saved 88.3% of modeled uplink bytes versus raw forwarding. The numeric rule preserved 98.6% of raw review readings. Gated Qwen plus JEV made the same decisions as heuristic JEV at the default weight. |
| [First live experiment](live-experiment.md) | Connected the running simulator, gateway, and independent UDP receiver. All 54 hard alerts arrived by two seconds. Thirteen arrived during a real Qwen request in the gated trials. |
| [Context-aware live comparison](context-experiment.md) | Held readings fixed while changing a preloaded note. Structured and keyword inputs delivered all 68 requested inspection readings with 60% fewer UDP payload bytes than raw forwarding. Qwen incorrectly turned all seven unsupported notes into active profiles. |
| Operator-confirmed live gateway | Tests an instruction entered or approved while the stream is active, with real packet checks before, during, and after the instruction. A second evaluation tests parsing on 24 new note phrasings. |

## Control semantics

- The Unix-domain socket lives in a temporary directory with owner-only access. It accepts one newline-terminated JSON object per connection. Cooja ingress and upstream UDP retain separate paths.
- `set` is an explicit structured instruction. `draft` proposes a profile and returns an ID. `approve` consumes that ID and optionally accepts corrected fields. `reject` removes the draft. `cancel` schedules a zone to fall back to heuristic JEV.
- Operator changes apply at the next two-second boundary according to the most recent Cooja clock message. The audit records that clock value and the scheduled boundary. A profile starts inclusively and expires exclusively. The previously approved profile for that zone is superseded. Expiry of a later profile does not revive an older one.
- A draft expires after ten simulated seconds. A new accepted revision invalidates outstanding drafts, and an inference finishing after an intervening revision is rejected. Repeated approval and approval of a rejected draft fail. One model translation may run at a time. Both drafting methods can resolve clear requests and declines locally while Qwen is busy.
- The assisted parser first checks that the note names one supported zone and duration. A matching keyword rule supplies the draft when available. Qwen handles remaining phrasing, and its zone and duration must agree with the explicit scope. The draft can still be wrong about intent.
- A confirmed raw or summary request constrains the action for that zone and interval. Heuristic JEV chooses the action elsewhere. The JEV cost coefficients remain the pilot's modeled coefficients.

## Live protocol

At approximately 78.8 simulated seconds, the driver rejects one draft and holds another to check stale approval. It requests a method-specific draft before applying any context. At 81.1 seconds, it enters or approves the lab instruction. The assisted draft correctly reads eight seconds from the note. The driver deliberately shortens the duration to six seconds to exercise editing and match the other methods. The lab starts forwarding raw records at 82 seconds. An independent hall summary runs from 84 through 86 seconds. Lab forwarding is canceled from 86 seconds, two seconds before its natural expiry. Before 82 and after 86, the lab falls back to heuristic JEV. The receiver logs actual IPv6 UDP bytes.

The scripted driver uses the same socket as the operator CLI. Its commands simulate intended operator actions for a deterministic comparison. Request latency measures software round trips. It supplies neither human decision time nor a measure of operator effort.

The run fails on mismatched source and receipt payloads, wrong aggregate values, misplaced raw records, unexpected policy revisions, inconsistent definitions of the same window, loss of trace equality within a topology/seed group, or a hard alert arriving after two seconds. Within each group, the verifier compares the exact UDP payloads and their multiplicities across methods, allowing arrival order to vary. A successful result includes commands, timed revisions, matched trace, gateway decisions, and independently captured receipts.

An initial run failed its pacing check when the host wall clock advanced by roughly one second. A fixed-policy regression run reproduced the failure with the old wall-clock path. New live runs now pace Cooja and measure source-to-receiver elapsed time with the host's monotonic clock. For this configuration, Java's elapsed timestamps and Python's monotonic timestamps share the WSL/Linux host clock. The gateway checks their order at each collector event. Earlier captures still use their original wall-clock fields.

A later attempt stopped before collector connection because the Gradle daemon could not start Java through the JDK spawn helper. Restarting the Gradle daemon and setting `JDK_JAVA_OPTIONS=-Djdk.lang.Process.launchMechanism=FORK` recovered the runner. `--reuse-from` verifies the simulator and model identifiers, validates the completed trial files, and runs the missing trials. Timing from failed captures is excluded.

## Reproduce the live experiment and parser comparison

Use the pinned Contiki-NG/Cooja, Java, and local Qwen from the [README](../README.md). Run from the repository root in WSL or Linux.

```bash
python3 -m unittest discover -s tests -v
python3 confirmed_experiment.py --out .cache/confirmed-repeat \
  --topologies mesh bottleneck --seeds 17 29 --notes tests/operator-holdout.json
```

Run the matched raw-forwarding and heuristic-JEV controls on the same elapsed-time clock. The comparison checks the trace hash within each topology and seed and counts in-scope raw record IDs at the independent receiver.

```bash
for topology in mesh bottleneck; do
  for seed in 17 29; do
    python3 live_experiment.py --out .cache/controls/$topology-$seed \
      --topology "$topology" --seed "$seed" --policies raw jev-heuristic
  done
done
python3 compare_confirmed_controls.py --confirmed .cache/confirmed-repeat \
  --baselines .cache/controls --out .cache/controls/comparison.json
```

For manual inspection, start `python3 confirmed_experiment.py --out .cache/manual --manual` and use the printed Unix socket path in a second terminal. The test stream runs in roughly real time once the simulated traffic starts. The CLI accepts the following JSON values.

```bash
python3 operator_control.py "$socket" '{"op":"status"}'
python3 operator_control.py "$socket" '{"op":"draft","method":"assisted","text":"Keep individual lab readings for six seconds."}'
python3 operator_control.py "$socket" '{"op":"approve","draft_id":1,"profile":{"zone":"lab","action":"raw","seconds":4}}'
python3 operator_control.py "$socket" '{"op":"set","profile":{"zone":"hall","action":"summary","seconds":2}}'
python3 operator_control.py "$socket" '{"op":"cancel","zone":"lab"}'
```

Use the returned ID for an actual approval. The manual run verifies receipts and timing. The scripted run additionally checks the full expected control sequence.

## Board replay and physical measurement

The replay runner uses a captured trace as input, regenerates the clock and collector events at the original rate, and runs the same operator actions and IPv6 UDP receiver. Cooja and Java stay outside the measurement interval.

```bash
python3 board_replay.py --capture results/confirmed/mesh-17-structured \
  --method structured --out .cache/board-structured
python3 board_replay.py --capture results/confirmed/mesh-17-structured \
  --method assisted --out .cache/board-assisted
```

On ARM Linux, pass `--server` with a compatible llama.cpp build and the same model file. Start a calibrated input power logger before the runner and align its timestamps with the emitted measurement start and end. Use the same board, input voltage, cooling, frequency governor, replay, and receiver across methods. Randomize method order across repetitions and keep idle, warm-model, and cold-start measurements distinct. Integrate logged watts over the marked interval. Both methods have to satisfy the same raw-delivery and alert conditions. The runner reports host process CPU seconds separately. A loopback receiver measures computation and local transport, while measuring the cost of a physical uplink requires a remote receiver on that interface. The available WSL host exposed no measurable gateway board or external meter.

For a synchronized meter export with columns `timestamp_ns,watts`, run `python3 meter_energy.py .cache/board-assisted/board-replay.json meter.csv`. The integrator requires samples covering the whole marked interval and uses interpolation at its boundaries. A fresh replay records both epoch and elapsed-time markers. The integrator rejects missing markers or a shift between the two clock intervals greater than 10 ms by default. This check is separate from synchronizing the power logger to the gateway. One WSL CPU replay showed a longer epoch interval than its peers despite matching elapsed telemetry pacing. CPU values use process counters and packet delays use the monotonic clock.

## Execution evidence

The [live summary](../results/confirmed/summary.json), [matched controls](../results/confirmed/controls.json), [per-note decisions](../results/confirmed/note-results.json), [holdout fixture](../tests/operator-holdout.json), [replay results](../results/confirmed/board-replay.json), and [clock-marker verification](../results/confirmed/clock-marker-check.json) provide the experiment inputs and results.

Each accepted Cooja trial includes the generated and collector events, a parsed CSV trace, topology and routing counters, the gateway audit, independently captured UDP receipts, and validator output. The top-level `summary.json` reports the confirmed trials. `baselines/` contains the raw and heuristic-JEV trials. `board-replays/` contains the audits and timing for the replay runs. `python3 docs/make_consolidated_report.py` regenerates the PDF from these data using ReportLab.

Each of the three entry methods produced the same delivered data within each topology and seed. All 72 hard alerts reached the receiver by the two-second deadline. The maximum source-to-receiver elapsed time was 155.5 ms. Each trial delivered all 45 or 46 target lab records and represented all 15 or 16 target hall records in the hall summary. The automated driver confirmed that drafts never applied by themselves, outdated approvals failed, the hall instruction expired, and the lab instruction could be canceled ahead of its expiry.

| Topology / seed | Requested lab raw records at receiver | Raw forwarding | Heuristic JEV | Confirmed policy |
|---|---:|---:|---:|---:|
| Mesh / 17 | 46 of 46 | 4,560 B | 646 B | 1,444 B |
| Mesh / 29 | 46 of 46 | 4,560 B | 741 B | 1,539 B |
| Bottleneck / 17 | 46 of 46 | 4,560 B | 646 B | 1,444 B |
| Bottleneck / 29 | 45 of 45 | 4,560 B | 741 B | 1,520 B |

Raw forwarding also delivered all 183 requested individual records across the four traces. Heuristic JEV delivered none of these records individually. Confirmed context delivered all of them with 66.25% to 68.33% fewer UDP payload bytes than raw forwarding. It added 779 to 798 bytes per run over heuristic JEV to supply that review detail. All 48 alert receipts in the controls met the deadline.

| Note parser | Exact actionable profiles | False drafts on non-actionable notes | Overall exact | Qwen calls |
|---|---:|---:|---:|---:|
| Keyword | 5/12 | 2/12 | 15/24 | 0 |
| Direct Qwen | 10/12 | 12/12 | 10/24 | 24 |
| Scope-checked assistance | 11/12 | 4/12 | 19/24 | 9 |

The assisted parser made one wrong action choice on an actionable note about individual hall measurements. It also offered four drafts for resolved, conditional, descriptive, or ambiguous notes. Two of those four came from the keyword fast path. Approval is the operational control for these failure modes. The note rates describe this small hand-authored fixture. The timings and the simulated operator's edits cannot establish whether people work faster with assistance.

The experiments varied layout and seed under the same scripted sensor workload and network stack. The gateway changes what it forwards after receiving a reading. The simulated radio workload does not change between paired methods, and the host's IPv6 UDP loopback leaves physical link costs out of the byte and CPU measurements. A field test would need real sensors, a separate gateway board and calibrated meter, and independent operators for the entry comparison.

In three matched gateway-only replays per method, median gateway-plus-replay CPU time was 0.419 s for structured entry and 0.393 s for assisted entry. The loaded model process added a median 4.59 CPU seconds across its threads during an assisted replay. That total includes background runtime activity plus one note request. It measures the WSL setup over a short replay interval. All 36 alert receipts in these replays met the same two-second deadline.

The final clock change passed all 17 automated tests. Fixed and gated JEV also passed live regression runs on an identical input trace. Their 12 alerts met the deadline, including three received during an active gated inference.

## Research overlap

Boyouk, Behnamian, and Dehkordi use language models offline to generate compact adaptive sampling policies and evaluate reconstruction accuracy at different sampling budgets. Their deterministic policy evaluation is an instructive comparison. Here the motes keep sampling at a fixed workload while a confirmed runtime instruction changes how the gateway sends already-collected readings. [Agentic compilation of adaptive sampling policies](https://doi.org/10.3390/s26175519)

Duarte et al. evaluate an adaptive collection framework for smart building network equipment using physical network events. Their controller changes collection frequency based on detected network state. The present workload evaluates temporary requests that switch environmental telemetry granularity and tests what remains available to an upstream operator. [Edge-based network telemetry for smart buildings](https://doi.org/10.3390/computers15110851)

The project's proposed contribution is the controlled end-to-end comparison of correct operator intent, exact raw-record availability, alert timing, and gateway uplink bytes. The [earlier literature comparison](context-experiment.md#prior-work-and-overlap) also covers typed IoT policies from natural language, invalid-instruction benchmarks, and policy-adaptive monitoring. These comparisons define the question tested here. A claim of comprehensive novelty would need a systematic search.

## Operator-note follow-up

A fresh local Qwen run reproduced the archived assisted baseline on the unchanged holdout. The separate [development set](../tests/operator-development.json) contains eight actionable requests and eight negative examples. Each cell below lists correct actionable profiles, false drafts and model calls, in that order. The intermediate comparison reuses the same direct Qwen answers for identical notes to isolate changes to the parser.

| Assisted parser | Development (8 + 8) | Holdout (12 + 12) | Earlier notes (9 + 7) |
|---|---|---|---|
| Before | 7 / 8 / 7 | 11 / 4 / 9 | 9 / 3 / 6 |
| Request intent check, replay | 7 / 0 / 4 | 11 / 0 / 7 | 9 / 0 / 3 |
| Explicit exclusions and separate samples, fresh Qwen | 8 / 0 / 0 | 12 / 0 / 3 | 9 / 0 / 2 |

On the 24-note holdout, keyword-only correct profiles rose from 5 to 9 and its false drafts fell from 2 to 0. Direct Qwen stayed at 10 correct profiles and 12 false drafts. The final assisted evaluation resolved nine actionable cases locally and used Qwen for the other three. Total assisted parsing time for all 24 notes was 2.98 s before and 1.00 s after in one local comparison. This timing includes no operator review. The model was already loaded and the direct Qwen comparison ran before each assisted parse, so prompt caching may affect timings.

The shared intent check requires a request cue and declines tentative language, unresolved choices and stand-alone prohibitions before either drafting path. A decline creates no approvable draft. The holdout failures were already known and informed the work. These are regression measurements on hand-written fixtures.

The next change recognizes wording for separate samples and distinguishes explicit exclusions from requested actions. A further seven-case development check found that historical commands, compound durations, and lists under a prohibition could still generate keyword drafts. All seven now decline before model inference. This English grammar is deliberately conservative. A valid shorthand without a request cue can be declined, and unfamiliar wording can still be misread. The operator can use structured entry when that happens.

The second [development challenge](../tests/operator-challenge.json) tested requests beyond the next-window API. Before the timing and scope checks, seven of eight actionable requests were correct and all eight negative cases generated drafts. After the change, all eight positives were correct and all eight negatives declined. Historical lookups, delayed starts and durations attached only to background events cannot be represented by the current control protocol. The check also covers reported or canceled instructions and several common unsupported locations. These examples do not cover every way to name a location or time interval.

The original model lock refused both a local draft and a local decline while a translation was in flight. Moving the deterministic step ahead of the lock allowed both to complete in the concurrency test. A second model request remains blocked. Approving the local draft invalidates the outstanding model result. A separate timeout test checks a 32 °C reading arriving after its window closed. It reaches the UDP send path while inference is blocked, then the next ordinary window uses heuristic JEV.

The unit suite also checks 648 positive and 1,296 negative wording variants across both supported zones, both actions, the six durations, three time representations, case and spacing. These are variations of nine templates and serve as regression checks. They do not constitute independent operator observations.

The three mesh/17 live methods matched the archived trace and exact UDP payloads. After moving the lock, four assisted reruns across mesh and bottleneck with seeds 17 and 29 also matched the corresponding archived traces and received payloads. All 183 requested lab records arrived. All 24 alerts met the two-second deadline, with a maximum elapsed time of 154.943 ms.

An additional [transfer fixture](../tests/operator-transfer.json) was written after the first two development sets. On these 16 notes, the original assisted parser got seven of eight actionable profiles right and offered eight false drafts. The first transfer evaluation got all eight actions right with two false drafts. One was a report about a prior command and one referred to a preceding interval. Both mistakes came from local matching. Subsequent development checks cover reported speech and retrospective time modifiers. The regression rerun produced eight correct profiles and zero false drafts. The first transfer result is the more informative measure for unfamiliar wording because we had seen the errors by the rerun.

A mesh/17 assisted run after that change matched the archived trace and received payloads again. It delivered 46 requested lab records, represented 16 hall samples in the summary, and delivered six alerts within 155.3 ms. This timed test used simulated motes and a local UDP receiver. The scripted request exercised Qwen, editing through the operator protocol, duplicate approval rejection and scheduled fallback.

An interrupted HTTP response previously raised an uncaught `IncompleteRead` in both model clients. A local test server now exercises this by closing the connection before sending the advertised body length. Operator drafting declines the request without changing the revision. The telemetry scorer records the failure and uses the same value and forwarding action as heuristic JEV.

After the HTTP fix, the complete 30-test suite passed in Ubuntu. A fresh mesh/17 assisted run and a separate gated telemetry run each reproduced their own archived source trace and exact received payloads. The assisted run sent 1,444 payload bytes and its slowest alert arrived in 154.628 ms. Gated telemetry sent 741 bytes and its slowest alert arrived in 155.262 ms. Four of its six alerts arrived during real model inference. These are regression checks for two different tasks. Only the assisted run requested detailed lab data.

### Repeat the comparison

For parser-only runs, use a fresh output directory per fixture. Each run saves predictions, errors, counts, and hashes for the notes, parser and model. The command exits unsuccessfully on model errors so a service outage cannot be mistaken for successful abstention. Live reuse also checks parser and operator control hashes and therefore requires a fresh run for archives created before these fields existed.

```bash
python3 confirmed_experiment.py --notes-only --notes tests/operator-development.json --out .cache/notes-dev
python3 confirmed_experiment.py --notes-only --notes tests/operator-challenge.json --out .cache/notes-challenge
python3 confirmed_experiment.py --notes-only --notes tests/operator-transfer.json --out .cache/notes-transfer
python3 confirmed_experiment.py --notes-only --notes tests/operator-holdout.json \
  --out .cache/notes-check --compare-notes results/confirmed
```

`note-comparison.json` includes the before and after counts and each changed prediction. The comparison checks the model and fixture hashes, matches results by method and note ID, and rejects duplicate rows, missing methods, inconsistent labels and model errors. Check direct Qwen predictions separately when attributing differences to parser logic. For the holdout comparison, direct Qwen predictions matched across versions.
