"""Builds reports/ANCHORLINE_Usage_Guide.pdf (static text; no live data, no credentials)."""
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import Paragraph, Preformatted, SimpleDocTemplate, Spacer, Table, TableStyle

base = getSampleStyleSheet()
B = ParagraphStyle("b", parent=base["BodyText"], fontName="Times-Roman", fontSize=11, leading=15)
H1 = ParagraphStyle("h1", parent=base["Heading1"], fontName="Times-Bold", fontSize=20, spaceAfter=6)
H2 = ParagraphStyle("h2", parent=base["Heading2"], fontName="Times-Bold", fontSize=14, spaceBefore=14, spaceAfter=4)
C = ParagraphStyle("c", parent=base["Code"], fontName="Courier", fontSize=9, leading=12,
                   backColor=colors.HexColor("#f1f4f8"), borderPadding=5, leftIndent=6)
CELL = ParagraphStyle("cell", parent=B, fontSize=10, leading=13)
BU = ParagraphStyle("bu", parent=B, leftIndent=14, firstLineIndent=-10, spaceAfter=2)


def bul(t):
    return Paragraph("&bull; " + t, BU)


def code(t):
    return [Preformatted(t, C), Spacer(1, 6)]


def table(rows, widths):
    t = Table([[Paragraph(c, CELL) for c in r] for r in rows], colWidths=widths, repeatRows=1)
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e1e7ef")),
                           ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#b8c2d0")),
                           ("VALIGN", (0, 0), (-1, -1), "TOP")]))
    return [t, Spacer(1, 8)]


el = [Paragraph("ANCHORLINE V2: Usage Guide", H1),
      Paragraph("News-driven US-equity trading intelligence. Paper and shadow trading only. Real-money execution is "
                "permanently blocked. This guide covers what the system is, how to open and read the dashboard, how to run "
                "it, and what to do when something is wrong.", B),
      Paragraph("1. What it does", H2),
      Paragraph("ANCHORLINE reads company news and passes each article through five stages. An article must pass every "
                "stage to become a (simulated) trade. Most articles are rejected, and that is by design.", B)]
el += table([["Stage", "Question it answers"],
             ["1. News classification", "Is this article about a tradable event for a stock in the universe?"],
             ["2. Investment analysis", "Does the event have positive expected value after costs?"],
             ["3. Risk analysis", "Do liquidity, spread, price, sector and portfolio limits allow it?"],
             ["4. Buy and sizing", "How many shares, at what risk per trade, with confirmation?"],
             ["5. Exit management", "When to exit: stop, target or maximum 3-trading-day hold."]], [140, 355])

el += [Paragraph("2. Opening the dashboard", H2),
       bul("Live link: <b>https://anchorline-dash.vercel.app</b> (public, read-only; no login, nothing can be changed from it)."),
       bul("Local full version (with controls): run the API (section 4) and open <b>http://127.0.0.1:8710</b>."),
       bul("The top bar shows the market clock (IST) and whether the worker is alive. A red banner saying the worker is not "
           "running means there was no heartbeat recently; nothing below it is live."),
       Paragraph("3. The 11 pages", H2)]
el += table([["Page", "Use it to"],
             ["Command Centre", "See portfolio, the five-stage funnel, equity curve and recent activity at a glance."],
             ["News Intelligence", "Browse every article with its status. Click one for its full decision journey."],
             ["Investment Analysis", "See stage 2 scores and rejections (for example negative expected value)."],
             ["Risk Management", "See which safety rule blocked an event and the current limits."],
             ["Buy Decisions", "See qualified events, sizing and the confirmation wait."],
             ["Positions &amp; Exits", "See open and closed simulated positions and exit reasons."],
             ["Backtesting Lab", "Read the V1 research results. The engine produced 0 trades; no profitable setup was validated."],
             ["Rubrics", "Read the plain-English scoring rules, weights and matrices."],
             ["Master Brain", "See the versioned rule set. Edits are local only and need approval."],
             ["Data &amp; System Health", "Check data sources, heartbeats, credential presence (never values) and errors."],
             ["Decision Audit", "See every rule change and control action with timestamps."]], [140, 355])

el += [Paragraph("Status words you will see", H2)]
el += table([["Status", "Meaning"],
             ["REJECTED_LOW_SCORE", "Stage 1 or 2 score too low. The most common outcome."],
             ["REJECTED_NEGATIVE_EXPECTANCY", "Expected value after costs is not positive."],
             ["REJECTED_RISK", "A deterministic safety limit blocked it."],
             ["BLOCKED_MISSING_DATA", "Data was missing. It is never silently replaced by zero."],
             ["WAITING_CONFIRMATION", "Passed analysis; waiting for price confirmation."],
             ["QUALIFIED", "Passed every stage (simulated order only)."]], [180, 315])

el += [Paragraph("4. Running it on your PC", H2),
       Paragraph("Open PowerShell in the <b>alpaca-downloader</b> folder. Secrets live only in the <b>.env</b> file there "
                 "(never commit or share it).", B),
       Paragraph("Start the worker (polls news every 30 s, runs the pipeline, syncs to Supabase):", B)]
el += code("python -m anchorline_app.worker")
el += [Paragraph("Start the local dashboard and API:", B)]
el += code("python -m uvicorn anchorline_app.api:app --host 127.0.0.1 --port 8710")
el += [Paragraph("Run one live tick over the last 6 hours (a quick check):", B)]
el += code("python scripts\\run_tick.py 6")
el += [Paragraph("Run the tests (102; mocked broker, no real services; a run can be slow):", B)]
el += code("python -m pytest tests -q")
el += [bul("Keep the PC awake while the worker runs. If it sleeps or restarts, the dashboard shows the worker banner "
           "until you restart it."),
       Paragraph("5. Modes and safety", H2)]
el += table([["Mode", "Behaviour"],
             ["A", "Analysis only."],
             ["B (default)", "Shadow: decisions are recorded, no orders are sent."],
             ["C", "Engineering paper test: needs the typed phrase ARM ENGINEERING PAPER TEST and a $2,500 cap."],
             ["D", "Blocked until a validated, approved strategy exists."]], [110, 385])
el += [Paragraph("Fixed limits (never changed automatically): 10% single stock, 25% sector, 0.2% risk per trade, 1% total "
                 "open risk, 2% daily loss, 5% drawdown, 10 positions, $10M average daily volume, 0.5% spread, $5 minimum "
                 "price, 3-trading-day maximum hold.", B),
       bul("<b>Kill switch</b> (local dashboard): stops new decisions immediately."),
       bul("Gemini gives optional plain-English explanations only. It has no access to orders, and safety checks never "
           "depend on it."),
       bul("News text is treated as untrusted data."),
       Paragraph("6. Data, cloud and deployment", H2),
       bul("The worker writes to a local database and pushes to Supabase. The public site reads Supabase through a "
           "SELECT-only role."),
       bul("Redeploy the public site: <b>python scripts\\build_vercel_bundle.py &lt;output folder&gt;</b>, then "
           "<b>vercel deploy --prod</b> from that folder."),
       bul("The live dashboard uses the free Alpaca IEX feed; the SIP feed is not available on the free plan."),
       Paragraph("7. Troubleshooting", H2)]
el += table([["Symptom", "What to do"],
             ["Worker banner / no recent heartbeat", "Start the worker (section 4). The first tick can take a few minutes."],
             ["All events BLOCKED_MISSING_DATA", "Check Data &amp; System Health. Confirm ALPACA_DATA_FEED is iex (the default)."],
             ["Pages slow", "Cold starts add about a second. Normal pages answer in 0.2 to 0.7 s."],
             ["Gemini explanation unavailable", "Check GEMINI_API_KEY is set; the rest of the system is unaffected."],
             ["GitHub push fails with 403", "The token needs Contents: Read and write on the repository."],
             ["Zero trades", "Expected. The V1 research found no validated profitable setup, and safety rules are not "
                             "relaxed to create trades."]], [170, 325])
el += [Paragraph("8. Honest limits", H2),
       bul("No profitable strategy has been validated; nothing here is investment advice."),
       bul("The Alpaca paper broker adapter has been tested only against a mock."),
       bul("Pilot window: 14 to 18 December 2026. Review the Decision Audit page before and after.")]

out = Path(__file__).resolve().parent.parent / "reports" / "ANCHORLINE_Usage_Guide.pdf"
SimpleDocTemplate(str(out), pagesize=A4, leftMargin=50, rightMargin=50, topMargin=48, bottomMargin=48,
                  title="ANCHORLINE V2 Usage Guide").build(el)
print(out)
