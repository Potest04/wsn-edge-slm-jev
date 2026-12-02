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
- A draft expires after ten simulated seconds. A new accepted revision invalidates outstanding drafts, and an inference finishing after an intervening revision is rejected. Repeated approval and approval of a rejected draft fail. One assisted translation may run at a time.
- The assisted parser first checks that the note names one supported zone and duration. A matching keyword rule supplies the draft when available. Qwen handles remaining phrasing, and its zone and duration must agree with the explicit scope. The draft can still be wrong about intent.
- A confirmed raw or summary request constrains the action for that zone and interval. Heuristic JEV chooses the action elsewhere. The JEV cost coefficients remain the pilot's modeled coefficients.

## Live protocol

At approximately 78.8 simulated seconds, the driver rejects one draft and holds another to check stale approval. It requests a method-specific draft before applying any context. At 81.1 seconds, it enters or approves the lab instruction. The assisted draft correctly reads eight seconds from the note. The driver deliberately shortens the duration to six seconds to exercise editing and match the other methods. The lab starts forwarding raw records at 82 seconds. An independent hall summary runs from 84 through 86 seconds. Lab forwarding is canceled from 86 seconds, two seconds before its natural expiry. Before 82 and after 86, the lab falls back to heuristic JEV. The receiver logs actual IPv6 UDP bytes.

The scripted driver uses the same socket as the operator CLI. Its commands simulate intended operator actions for a deterministic comparison. Request latency measures software round trips. It supplies neither human decision time nor a measure of operator effort.

The run fails on mismatched source and receipt payloads, wrong aggregate values, misplaced raw records, unexpected policy revisions, inconsistent definitions of the same window, loss of trace equality within a topology/seed group, or a hard alert arriving after two seconds. A successful result includes commands, timed revisions, matched trace, gateway decisions, and independently captured receipts.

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
