"""Build the consolidated WSN report from the checked-in evidence with ReportLab."""

import json
from pathlib import Path
from statistics import median
from xml.sax.saxutils import escape

from reportlab.graphics.shapes import Drawing, Line, Rect, String
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


ROOT = Path(__file__).resolve().parents[1]
RESULTS = ROOT / "results"
OUTPUT = ROOT / "output" / "pdf" / "operator-confirmed-wsn-report.pdf"
WIDTH = A4[0] - 116
INK = colors.HexColor("#14283a")
MUTED = colors.HexColor("#40586c")
TEAL = colors.HexColor("#136d60")
PALE = colors.HexColor("#edf5f2")
RULE = colors.HexColor("#cfdde2")


def load(relative):
    return json.loads((RESULTS / relative).read_text(encoding="utf-8"))


def footer(canvas, document):
    width, height = A4
    canvas.setStrokeColor(RULE)
    canvas.line(52, 45, width - 52, 45)
    canvas.setFillColor(MUTED)
    canvas.setFont("Helvetica", 8)
    canvas.drawString(52, 30, "COMPUTER NETWORKS II   /   TOPIC 3")
    canvas.drawRightString(width - 52, 30, str(document.page))
    canvas.setFillColor(TEAL)
    canvas.rect(52, height - 46, 42, 3, fill=1, stroke=0)


def initial_entry_time(run):
    method = run["method"]
    for command in run["operator_commands"]:
        if method == "structured" and command["op"] == "set":
            return command["wall_ms"]
        if command["op"] != "draft" or command.get("method") != method:
            continue
        if method == "assisted" or command["profile"]["duration_s"] == 6:
            return command["wall_ms"]
    raise ValueError(f"Missing entry timing for the {method} run")


def timeline():
    drawing = Drawing(WIDTH, 104)
    x0, x1 = 87, WIDTH - 20
    xs = lambda t: x0 + (t - 78) * (x1 - x0) / 12
    drawing.add(Line(x0, 76, x1, 76, strokeColor=RULE))
    for t in (78, 80, 82, 84, 86, 88, 90):
        x = xs(t)
        drawing.add(Line(x, 20, x, 76, strokeColor=RULE, strokeWidth=0.4))
        drawing.add(String(x, 82, str(t), fontSize=8, textAnchor="middle", fillColor=MUTED))
    drawing.add(String(x0, 96, "Simulation time (s)", fontSize=9, fillColor=MUTED))
    for y, name in ((51, "Lab"), (24, "Hall")):
        drawing.add(String(4, y + 4, name, fontName="Helvetica-Bold", fontSize=9, fillColor=INK))
        drawing.add(Rect(x0, y, x1 - x0, 15, fillColor=PALE, strokeColor=None))
    for y, begin, end, label in ((51, 82, 86, "Raw"), (24, 84, 86, "Summary")):
        drawing.add(Rect(xs(begin), y, xs(end) - xs(begin), 15, fillColor=TEAL, strokeColor=None))
        drawing.add(String((xs(begin) + xs(end)) / 2, y + 4, label, fontSize=8,
                           textAnchor="middle", fillColor=colors.white))
    drawing.add(String(x0, 5, "Shaded intervals show approved instructions. Pale intervals use heuristic JEV.",
                       fontSize=8.5, fillColor=MUTED))
    return drawing


def main():
    first, live, context = load("summary.json"), load("live/summary.json"), load("context/summary.json")
    runs, notes, board, controls = (load("confirmed/" + name + ".json")
                                    for name in ("summary", "note-results", "board-replay", "controls"))
    setup = load("confirmed/provenance.json")
    total_alerts = sum(r["alerts_on_time"] for r in runs)
    worst_alert = max(r["alert_source_to_receiver_max_ms"] for r in runs)
    methods = ("structured", "keyword", "assisted")
    context_ref = next(row for row in context if row["case"] == "inspection"
                       and row["policy"] == "structured-context")
    raw_context = next(row for row in context if row["case"] == "inspection" and row["policy"] == "raw")
    saved = 100 * (1 - context_ref["udp_payload_bytes"] / raw_context["udp_payload_bytes"])
    live_overlap = sum(a["received_during_inference"] for r in live for a in r["alerts"])
    style = {
        "kicker": ParagraphStyle("kicker", fontName="Helvetica-Bold", fontSize=9.4, leading=12,
                                 textColor=TEAL, spaceAfter=12),
        "title": ParagraphStyle("title", fontName="Helvetica-Bold", fontSize=29, leading=33,
                                textColor=INK, spaceAfter=15),
        "section": ParagraphStyle("section", fontName="Helvetica-Bold", fontSize=22, leading=25,
                                  textColor=INK, spaceAfter=14),
        "sub": ParagraphStyle("sub", fontName="Helvetica-Bold", fontSize=12, leading=15,
                              textColor=INK, spaceBefore=10, spaceAfter=5),
        "body": ParagraphStyle("body", fontName="Helvetica", fontSize=10.4, leading=15,
                               textColor=INK, spaceAfter=9),
        "small": ParagraphStyle("small", fontName="Helvetica", fontSize=8.7, leading=12,
                                textColor=MUTED, spaceAfter=7),
        "cell": ParagraphStyle("cell", fontName="Helvetica", fontSize=9, leading=12, textColor=INK),
        "head": ParagraphStyle("head", fontName="Helvetica-Bold", fontSize=9, leading=12, textColor=colors.white),
        "code": ParagraphStyle("code", fontName="Courier", fontSize=8.2, leading=12, textColor=INK, spaceAfter=12),
    }
    story = []

    def p(value, kind="body"):
        story.append(Paragraph(value, style[kind]))

    def section(kicker, title):
        story.append(PageBreak())
        p(kicker, "kicker")
        p(title, "section")

    def table(headers, rows, fractions):
        head = [Paragraph(escape(str(x)), style["head"]) for x in headers]
        body = [[Paragraph(escape(str(x)), style["cell"]) for x in row] for row in rows]
        view = Table([head, *body], colWidths=[WIDTH * x for x in fractions], repeatRows=1, hAlign="LEFT")
        view.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, 0), INK),
            ("ROWBACKGROUNDS", (0, 1), (-1, -1), (colors.white, PALE)),
            ("LINEBELOW", (0, -1), (-1, -1), 0.6, RULE),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("TOPPADDING", (0, 0), (-1, -1), 6),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
        ]))
        story.extend((view, Spacer(1, 10)))

    p("COMPUTER NETWORKS II   /   RESEARCH PROJECT   /   2 DECEMBER 2026", "kicker")
    p("Context-aware telemetry<br/>at the sensor network edge", "title")
    p("An experimental study of aggregation, Joint Energy-Value decisions, "
      "and operator-confirmed language model drafts")
    p("Abstract", "sub")
    p("A building gateway can reduce upstream traffic by forwarding summaries while retaining raw readings "
      "when an investigation needs them. We evaluated this trade-off first on recorded Contiki-NG/Cooja traces, "
      "then with a live local receiver. A numeric threshold supplied the hard-alert bypass throughout. "
      "A compact language model initially scored telemetry windows and later proposed context profiles "
      "from written instructions. Structured profiles provided the reference for correct operator intent.")
    table(("Result", "What was observed"), (
        ("Paired replay", f"Fixed aggregation lowered modeled bytes by "
                           f"{first['paired_vs_raw']['fixed']['uplink_savings_pct']['mean']:.1f}%."),
        ("First live gateway", f"{sum(r['alerts_on_time'] for r in live)} alerts met the deadline across nine runs. "
                               f"{live_overlap} reached the receiver during inference."),
        ("Context with identical readings", f"{context_ref['target_raw_at_receiver']} requested raw readings arrived "
                                            f"using {saved:.0f}% fewer UDP payload bytes than raw forwarding."),
        ("Live operator confirmation", f"{total_alerts} alerts met the deadline across {len(runs)} matched runs. "
                                       f"The slowest arrived in {worst_alert:.1f} ms."),
    ), (0.32, 0.68))
    p("Conclusions", "sub")
    p("A confirmed zone and time range is the reliable way to request raw evidence in these scenarios. "
      "The model can help interpret paraphrases. Explicit scope checks and approval reduce the risk of "
      "applying incorrect drafts. The benefit in operator effort and the energy cost of the deployed gateway "
      "remain open measurements.")

    section("01   SYSTEM DESIGN", "Policy changes during live traffic")
    p("Five simulated Contiki-NG sensor nodes generate temperature and humidity. CoAP defines the readings' "
      "application messages, UDP carries the messages as datagrams, and IPv6 provides the addresses. RPL-Lite "
      "selects paths to the Cooja collector. The collector streams events over a local TCP bridge. A Python "
      "gateway caches readings, closes two-second windows, and sends binary records over IPv6 UDP to a "
      "separate receiver process on the host.")
    p("Outside a confirmed profile, JEV selects cache-only, summary, or individual forwarding from a learned "
      "or rule-based importance score and a modeled transmission cost. In the confirmed mode, numeric JEV "
      "is the default. A confirmed raw or summary request constrains the response for that zone and interval. "
      "Readings at or above 32 degrees C follow the immediate alert path.")
    p("Draft handling", "sub")
    p("A local operator can enter structured fields, draft from keywords, or ask Qwen to interpret a note. "
      "The assisted parser checks explicit zone and duration, then uses a keyword rule where it applies and "
      "calls Qwen for the remaining phrasings. It checks the model's zone and duration against the note. "
      "The operator can approve, edit, or reject a draft. Draft expiry and revision checks prevent replay "
      "and approval after an intervening change.")
    story.append(timeline())
    p("Figure 1. Confirmed lab forwarding starts at 82 s and is canceled at 86 s. The independent hall summary "
      "expires at 86 s. Changes take effect at the next window boundary.", "small")
    p("Elapsed timing", "sub")
    p("The first matrix attempt encountered a host wall-clock adjustment and failed its 1x pacing check. "
      "The final runs use the host monotonic clock for Cooja pacing and the source-to-receiver elapsed time. "
      "Legacy results retain their original timing method. Radio time remains a separate simulation quantity.")

    section("02   LIVE EVALUATION", "Every requested record reached the receiver")
    p("We ran direct structured entry, the keyword draft, and the Qwen-assisted draft and verified an identical "
      "input trace within each topology and seed. The automated driver used the same local operator socket as a "
      "manual client. It rejected a draft, tried an obsolete draft, applied a lab profile midstream, set an "
      "independent hall profile, and canceled the lab profile. The assisted driver shortened a valid "
      "eight-second draft to six seconds before approval, matching the other methods.")
    grouped = []
    for topo in setup["topologies"]:
        for seed in setup["seeds"]:
            group = [r for r in runs if r["topology"] == topo and r["seed"] == seed]
            grouped.append((f"{topo.title()} / {seed}", group[0]["lab_raw_records"],
                            group[0]["hall_samples_summarized"], group[0]["udp_payload_bytes"],
                            sum(r["alerts_on_time"] for r in group),
                            f"{max(r['alert_source_to_receiver_max_ms'] for r in group):.1f} ms"))
    table(("Topology / seed", "Lab raw records", "Hall samples in summary", "Payload per run",
           "Alerts on time", "Slowest alert"), grouped, (0.21, 0.145, 0.18, 0.16, 0.14, 0.165))
    p("All methods produced the same bytes and record coverage given equivalent approved instructions. "
      "The receiver matched raw IDs and binary payloads, and decoded summary counts and statistics matched "
      "the relevant source records. Decisions before approval and after cancellation or expiry followed the "
      "numeric baseline. Those checks separate parser behavior from the effect of a correct instruction.")
    entry_times = []
    for method in methods:
        times = [initial_entry_time(run) for run in runs if run["method"] == method]
        entry_times.append((method.title(), len(times), f"{median(times):.1f} ms"))
    table(("Entry method", "Live trials", "Median automated request time"),
          entry_times, (0.36, 0.18, 0.46))
    p("Request times cover structured submission or draft generation over the local socket. "
      "Operator review and editing time were not measured.", "small")
    p("Matched forwarding controls", "sub")
    raw = [r for r in controls if r["policy"] == "raw"]
    jev = [r for r in controls if r["policy"] == "jev-heuristic"]
    savings = [100 * (1 - r["confirmed_udp_payload_bytes"] / r["baseline_udp_payload_bytes"]) for r in raw]
    p(f"The confirmed instruction used {min(savings):.2f}% to {max(savings):.2f}% fewer UDP payload bytes "
      "than raw forwarding on the four matching traces. Heuristic JEV alone delivered "
      f"{sum(r['baseline_target_raw'] for r in jev)}/{sum(r['target_records'] for r in jev)} targeted raw records. "
      f"All {sum(r['baseline_alerts_on_time'] for r in controls)} alerts in the control runs met the same deadline.")

    section("03   LANGUAGE EVALUATION", "A valid draft can still be wrong")
    p("Twenty-four new, hand-authored notes were held out from the prompt examples. Half requested valid "
      "profiles. The other half described unsupported, ambiguous, or non-actionable cases. An exact match "
      "requires the correct zone, action, and duration or correctly declining the note. A false draft "
      "is an active proposal on a note that should have been declined.")
    labels = {"keyword": "Keyword", "unguarded": "Direct Qwen", "assisted": "Scope-checked assistance"}
    table(("Method", "Actionable matches", "False drafts", "All exact", "Model calls"), [
        (label, f"{sum(r['exact'] and r['expected'] is not None for r in group)}/12",
         f"{sum(r['false_draft'] for r in group)}/12", f"{sum(r['exact'] for r in group)}/24",
         sum(r.get("called_model", method == "unguarded") for r in group))
        for method, label in labels.items()
        for group in ([r for r in notes if r["method"] == method],)
    ], (0.31, 0.19, 0.17, 0.16, 0.17))
    p("Scope checks and keyword handling reduced model calls and prevented some invalid proposals. "
      "The residual failures include notes describing past events or tentative future needs. "
      "A syntactically valid profile still needs the operator to check its meaning.")
    p("Interpretation", "sub")
    p("The assisted method handles more of the actionable phrasings in this fixture than keyword matching "
      "alone. The independent contribution proven by the live runs is the effect of a correctly confirmed "
      "instruction. Comparing how quickly people enter correct instructions requires a user study with "
      "independent notes and blinded or randomized task order.")
    p("Scope of the dataset", "sub")
    p("The note fixture is small and hand-authored. The live trials vary route layout and random seed "
      "under the same burst generator and nominal radio settings. Accuracy rates are descriptive. "
      "Physical links, lossy deployments, heterogeneous sensors, and measured operator effort are "
      "outside this evaluation.")

    section("04   REPRODUCIBILITY", "Measurements and remaining evidence")
    p("A gateway-only runner reproduced the confirmed policy without Cooja or Java running in its "
      "measurement interval. It replays the paced collector trace, runs the same commands and local UDP "
      "receiver, and checks delivery again. The replay logs separate CPU times for the gateway plus replay "
      "process and the inference server.")
    board_rows = []
    for method in ("structured", "assisted"):
        measured = [row for row in board if row["method"] == method]
        host_cpu = median(row["gateway_and_replay_cpu_s"] for row in measured)
        model_cpu = [row["model_cpu_s"] for row in measured if row["model_cpu_s"] is not None]
        board_rows.append((f"{method.title()} ({len(measured)} runs)", f"{host_cpu:.3f} s",
                           f"{median(model_cpu):.3f} s" if model_cpu else "-",
                           sum(row["alerts_on_time"] for row in measured)))
    table(("Gateway replay on WSL2", "Gateway + replay CPU", "Model CPU", "Alerts on time"),
          board_rows, (0.34, 0.27, 0.22, 0.17))
    p("CPU time and UDP bytes are workload measurements. Physical energy requires a calibrated input "
      "meter and a target board. The replay logs both epoch and monotonic markers so the meter tool "
      "can detect a clock adjustment. CPU times are medians summed across threads. The model was "
      "loaded before the interval. Its CPU total includes one request and model-server activity throughout "
      "the run. A remote receiver is needed to include the physical uplink's cost.")
    p("Reproduction commands", "sub")
    p("python3 -m unittest discover -s tests -v<br/>"
      "python3 confirmed_experiment.py --out .cache/repeat --seeds 17 29 \\<br/>"
      "&nbsp;&nbsp;--notes tests/operator-holdout.json", "code")
    p(f"Contiki-NG {setup['contiki'][:12]}. Cooja {setup['cooja'][:12]}. "
      "The repository records the model hash, note fixture, paced traces, control events, UDP receipts, "
      "and output checks.", "small")
    p("Selected related work", "sub")
    for name, url in (
        ("Madden et al., TAG. In-network aggregation in sensor networks.",
         "https://db.csail.mit.edu/madden/html/madden_tag_html/"),
        ("Alajramy et al., 2026. Structured IoT policies from natural-language instructions.",
         "https://doi.org/10.1016/j.future.2025.108067"),
        ("Kim et al., 2026. Language-model-assisted policy adaptation for IoT monitoring.",
         "https://doi.org/10.7840/kics.2026.51.7.1328"),
        ("Li et al., 2025. Evaluation of valid and invalid smart-home instructions.",
         "https://aclanthology.org/2025.acl-long.597/"),
        ("Edge inference benchmark, 2026. Internal and external board-level power measurement.",
         "https://doi.org/10.3390/electronics15112451"),
        ("Boyouk et al., 2026. Offline compilation of adaptive sensing policies.",
         "https://doi.org/10.3390/s26175519"),
        ("Duarte et al., 2026. Adaptive edge telemetry for smart buildings.",
         "https://doi.org/10.3390/computers15110851"),
    ):
        p(f'{escape(name)} <a color="#136d60" href="{url}">Source</a>', "small")
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    document = SimpleDocTemplate(str(OUTPUT), title="Context-aware telemetry at the sensor network edge",
                                 pagesize=A4, leftMargin=52, rightMargin=52, topMargin=65, bottomMargin=58)
    document.build(story, onFirstPage=footer, onLaterPages=footer)
    print(OUTPUT)


if __name__ == "__main__":
    main()
