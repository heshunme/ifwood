from pcw.audit import run_audit


def test_static_alpha_answer_comparison_and_causal_ablation():
    report = run_audit()
    assert report["passed"]
    assert report["alpha"]["flips"] == 0
    assert report["alpha"]["total"] == 40
    assert report["fixed_questions"]["answer_changes"] == 2
    assert [c["result"]["answer"] for c in report["cause_ablation"]] == [False, True, True]
    assert report["evidence_failures"] == []
    assert [r["count"] for r in report["rooms_regression"]] == [2, 0]
    assert all(r["passed"] for r in report["rooms_regression"])
