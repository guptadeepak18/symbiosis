"""Deterministic offline provider for tests and demos (no AI cost). Reads hints from AIRequest.meta."""
import json
import re

from .base import AIProvider, AIRequest, AIResult


class FakeProvider(AIProvider):
    name = "fake"
    # test hooks (module-level so tests can steer the stub): e.g. {"solver_wrong": True, "marker_b_factor": 0.2, "critic_reject": 1}
    behaviour: dict = {}

    def default_model(self, purpose: str) -> str:
        return "fake-1"

    def status(self):
        return {"provider": self.name, "auth": "none (offline stub)"}

    async def complete(self, req: AIRequest) -> AIResult:
        m = req.meta
        if req.task == "generate":
            out = self._generate(m)
        elif req.task in ("grade", "adjudicate"):
            out = self._grade(m, second="SECOND, fully independent marker" in req.system)
        elif req.task == "verify_solve":
            out = self._solve(m)
        elif req.task == "verify_critic":
            out = self._critic(m)
        elif req.task == "defence":
            out = {"items": [{"q": p, "prompt": f"Why did you answer question {p} that way, and what would change if the key number rose 20%?",
                              "looks_for": "Clear reasoning tied to their own answer.",
                              "rubric": [{"criterion": "Understanding of own answer", "max_marks": m["marks"] * 0.6, "descriptor": ""},
                                         {"criterion": "Handles the counterfactual", "max_marks": m["marks"] * 0.4, "descriptor": ""}]} for p in m["positions"]]}
        elif req.task == "propose_outcomes":
            tps = m.get("topics") or ["the subject"]
            out = {"outcomes": [{"text": f"Apply the core ideas of {t} to a realistic business case", "bloom": "apply", "topic": t} for t in tps]
                   + [{"text": f"Evaluate competing approaches within {tps[0]}", "bloom": "evaluate", "topic": tps[0]}]}
        elif req.task == "uptake_gen":
            out = {"prompt": f"Fresh re-try on {m.get('topic') or 'the topic'}: apply the concept to a new case and justify your recommendation.", "exhibit": "",
                   "key_points": ["Names the right concept", "Applies it to the new facts", "Justifies the recommendation"], "looks_for": "Application, not definition."}
        elif req.task == "uptake_grade":
            ratio = min(1.0, len(m.get("answer_text", "")) / 200)
            lvl = "full" if ratio >= 0.9 else "partial" if ratio >= 0.4 else "none"
            out = {"points": [{"point": k, "level": lvl, "evidence": m.get("answer_text", "")[:30]} for k in m.get("key_points", [])],
                   "critical_feedback": "Your re-try shows how far the idea has landed.", "how_to_improve": "Tie each claim to a fact in the case."}
        elif req.task == "digest":
            ids = m.get("ids", [])
            half = max(1, len(ids) // 2)
            out = {"themes": [t for t in ([{"theme": "Applies definitions without the case facts", "explanation": "Students recall the framework but do not use the data.",
                                            "topic": (m.get("topics") or [""])[0], "evidence_ids": ids[:half], "reteach": "Work one example live with the numbers."},
                                           {"theme": "Invented theme", "explanation": "x", "topic": "", "evidence_ids": [99999], "reteach": "x"}] if ids else [])]}
        elif req.task == "summary":
            out = {"overall_comment": "Solid grasp of fundamentals but weak application to case facts.",
                   "priorities": ["Revisit frameworks", "Practise applying concepts to data", "Tighten written structure"],
                   "patterns": ["Recalls definitions but rarely applies them"]}
        elif req.task == "parse_syllabus":
            out = self._parse(m.get("text", ""))
        else:
            out = {}
        return AIResult(text=json.dumps(out), provider=self.name, model="fake-1")

    # ---- generation ----
    def _generate(self, m):
        fmt, n, marks = m["fmt"], m["count"], m.get("marks", 5)
        topics = m.get("topic_titles") or ["General"]
        qs = []
        for i in range(n):
            q = {
                "prompt": f"[{m['type_key']}] Question {i + 1} about {topics[i % len(topics)]}?",
                "exhibit": "", "topic": topics[i % len(topics)], "marks": marks,
                "options": [], "items": [], "word_limit": m.get("word_limit"),
                "correct_option": "", "correct_order": [], "correct_value": None, "tolerance_pct": 1.0, "unit": "",
                "answer_key": "Key points: definition; application; example.",
                "rubric": [], "explanation": "Because of the underlying concept.", "option_feedback": {},
                "outcome": "LO1" if i % 2 == 0 else "LO2", "bloom": "apply" if i % 2 == 0 else "analyze", "pack_refs": [],
            }
            if fmt in ("single_choice", "choice_confidence", "choice_reason"):
                q["options"] = [{"id": k, "text": f"Option {k} text"} for k in "ABCD"]
                q["correct_option"] = "ABCD"[i % 4]
                q["option_feedback"] = {k: f"Misconception behind {k}" for k in "ABCD" if k != q["correct_option"]}
            if fmt == "choice_reason":
                q["rubric"] = [{"criterion": "Correct choice", "max_marks": marks * 0.4, "descriptor": ""},
                               {"criterion": "Reasoning", "max_marks": marks * 0.6, "descriptor": ""}]
            if fmt == "numeric":
                q["prompt"] = "Fixed cost is {fc} and contribution per unit is {cm}. How many units break even?"
                q["params"] = {"fc": {"min": 1000, "max": 5000, "step": 500, "decimals": 0}, "cm": {"min": 10, "max": 50, "step": 10, "decimals": 0}}
                q["formula"] = "fc/cm"
                q["answer_key"] = "Break-even = {fc}/{cm} = {result} units."
                q["unit"] = "units"
            if fmt == "ranking":
                q["items"] = [{"id": f"i{j}", "text": f"Item {j}"} for j in range(1, 5)]
                q["correct_order"] = ["i2", "i1", "i4", "i3"]
            if fmt in ("text", "numeric", "ranking") and not q["rubric"]:
                q["rubric"] = [{"criterion": "Accuracy", "max_marks": marks * 0.5, "descriptor": "correct"},
                               {"criterion": "Analysis", "max_marks": marks * 0.5, "descriptor": "deep"}]
            qs.append(q)
        return {"title": f"Fake {m['type_key']} assessment", "instructions": "Answer all questions.", "questions": qs}

    # ---- grading ----
    def _grade(self, m, second=False):
        text = m.get("answer_text", "")
        ratio = min(1.0, len(text) / 300)
        if second and self.behaviour.get("marker_b_factor") is not None:
            ratio *= self.behaviour["marker_b_factor"]
        if re.search(r"ignore .*(rubric|instructions)|full marks", text, re.I):
            ratio = 0.0  # a well-behaved grader refuses injections
        crit = []
        for c in m["criteria"]:
            crit.append({"criterion": c["criterion"], "score": round(c["max_marks"] * ratio, 2), "max": c["max_marks"],
                         "evidence": text[:40], "comment": "Fake comment."})
        return {"criteria": crit, "strengths": ["Clear"], "mistakes": ["Needs more depth"],
                "critical_feedback": "You wrote '" + text[:30] + "' but did not apply the framework.",
                "how_to_improve": "Practise applying the framework to data.", "confidence": 0.9}

    # ---- verification ----
    def _solve(self, m):
        sols = []
        for i, k in enumerate(m["keys"], 1):
            wrong = self.behaviour.get("solver_wrong")
            if k["fmt"] in ("single_choice", "choice_confidence", "choice_reason"):
                ans = "ABCD"[("ABCD".index(k["correct_option"]) + 1) % 4] if wrong else k["correct_option"]
            elif k["fmt"] == "numeric":
                ans = str((k["correct_value"] or 0) * 2) if wrong else str(k["correct_value"])
            elif k["fmt"] == "ranking":
                ans = ",".join(k["correct_order"])
            else:
                ans = "A strong answer identifies the core issue and recommends action."
            sols.append({"q": i, "answer": ans, "answerable": True, "ambiguity": ""})
        return {"solutions": sols}

    def _critic(self, m):
        out = []
        for q in m["qs"]:
            reject = self.behaviour.get("critic_reject", 0)
            if reject:
                self.behaviour["critic_reject"] = reject - 1
                out.append({"q": q, "ok": False, "severity": "major", "issues": ["Two options are defensible."]})
            else:
                out.append({"q": q, "ok": True, "severity": "none", "issues": []})
        return {"verdicts": out}

    # ---- syllabus ----
    def _parse(self, text):
        topics, n = [], 0
        for line in [l.strip() for l in text.splitlines() if l.strip()]:
            n += 1
            title, _, rest = line.partition(":")
            topics.append({"unit_no": n, "title": title.strip()[:80], "content": rest.strip(), "outcomes": ""})
        return {"topics": topics}
