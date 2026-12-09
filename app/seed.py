"""Sample subjects + syllabus so the app is usable immediately.  Run:  python -m app.seed
Safe to re-run (skips subjects whose code already exists). Admins can edit/replace all of this in the UI."""
from sqlmodel import Session, select

from .db import get_engine, init_db
from .models import Subject, SyllabusTopic

SAMPLE = [
    ("MKT101", "Marketing Management", 1, [
        ("Marketing fundamentals", "Marketing concepts, orientations, marketing environment, value creation and customer-centricity"),
        ("Segmentation, Targeting, Positioning", "Bases of segmentation, targeting strategies, positioning maps, differentiation, value propositions"),
        ("Product and brand decisions", "Product levels, product life cycle, new product development, brand equity, brand architecture, packaging"),
        ("Pricing strategies", "Cost-, competition- and value-based pricing, price elasticity, price discrimination, pricing in the product life cycle"),
        ("Distribution and promotion", "Channel design, channel conflict, integrated marketing communications, digital marketing basics, sales promotion"),
    ]),
    ("FIN101", "Financial Management", 1, [
        ("Time value of money", "Present and future value, annuities, perpetuities, effective rates, loan amortisation"),
        ("Capital budgeting", "NPV, IRR, payback, profitability index, cash flow estimation, project ranking, capital rationing"),
        ("Cost of capital", "Cost of debt, equity (CAPM, dividend growth), WACC, marginal vs average cost"),
        ("Capital structure and leverage", "Operating and financial leverage, EBIT-EPS analysis, MM theorems, trade-off theory, pecking order"),
        ("Working capital management", "Operating cycle, cash, receivables and inventory management, short-term financing"),
    ]),
    ("OPS101", "Operations Management", 1, [
        ("Operations strategy", "Operations as competitive weapon, order winners and qualifiers, process choice, product-process matrix"),
        ("Capacity and process analysis", "Capacity planning, bottlenecks, Little's law, process flow analysis, utilisation"),
        ("Inventory management", "EOQ, safety stock, reorder point, ABC analysis, newsvendor model"),
        ("Quality management", "TQM, Six Sigma, statistical process control, Kaizen, cost of quality"),
        ("Supply chain basics", "Bullwhip effect, supply chain coordination, sourcing, logistics decisions"),
    ]),
    ("STR201", "Strategic Management", 2, [
        ("Strategy foundations", "Vision, mission, strategic intent, levels of strategy, strategic management process"),
        ("External analysis", "PESTEL, Porter's five forces, industry life cycle, strategic groups"),
        ("Internal analysis", "Resource-based view, VRIO, core competencies, value chain, dynamic capabilities"),
        ("Business and corporate strategy", "Generic strategies, diversification, BCG and GE matrices, vertical integration, M&A, alliances"),
        ("Strategy implementation and control", "Structure, culture, balanced scorecard, strategic change, governance"),
    ]),
    ("ANA201", "Business Analytics", 2, [
        ("Descriptive analytics", "Data types, summary statistics, visualisation, data quality and cleaning"),
        ("Regression and forecasting", "Simple and multiple regression, interpretation of coefficients, diagnostics, time-series forecasting"),
        ("Classification and segmentation", "Logistic regression, decision trees, clustering, model evaluation (precision, recall, ROC)"),
        ("Decision analytics", "Decision trees, expected value, sensitivity analysis, linear programming basics, simulation"),
        ("Analytics in practice", "A/B testing, KPIs and dashboards, ethics and bias in data, communicating insights"),
    ]),
]


def seed() -> None:
    init_db()
    with Session(get_engine()) as s:
        for code, name, year, topics in SAMPLE:
            if s.exec(select(Subject).where(Subject.code == code)).first():
                continue
            subj = Subject(code=code, name=name, year=year, syllabus_text="\n".join(f"Unit {i}: {t}: {c}" for i, (t, c) in enumerate(topics, 1)))
            s.add(subj)
            s.commit()
            s.refresh(subj)
            for i, (t, c) in enumerate(topics, 1):
                s.add(SyllabusTopic(subject_id=subj.id, unit_no=i, title=t, content=c))
            s.commit()
            print(f"seeded {code} {name}")


if __name__ == "__main__":
    seed()
