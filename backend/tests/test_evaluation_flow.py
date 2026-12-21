"""End-to-end: providers → prompts → datasets → async evaluation → results → experiments → regression → alerts."""

from __future__ import annotations

import io
import json

from tests.conftest import ApiClient, drain, mock_provider_id

QA_ROWS = [
    {"id": "r1", "input": {"question": "How long do reset links last?"}, "expected_output": "Reset links expire after 30 minutes.",
     "reference_context": ["Reset links expire after 30 minutes.", "Passwords must be 12 characters."]},
    {"id": "r2", "input": {"question": "Where do I change my password?"}, "expected_output": "Use the Account Settings page.",
     "reference_context": ["Use the Account Settings page to change your password.", "Billing lives under Organization."]},
    {"id": "r3", "input": {"question": "What is the minimum password length?"}, "expected_output": "Passwords must be 12 characters.",
     "reference_context": ["Passwords must be 12 characters.", "Reset links expire after 30 minutes."]},
    {"id": "r4", "input": {"question": "Who can view invoices?"}, "expected_output": "Organization owners can view invoices.",
     "reference_context": ["Organization owners can view invoices.", "Developers can create prompts."]},
]


async def _setup(api: ApiClient) -> tuple[str, str, str]:
    provider = await mock_provider_id(api)
    jsonl = "\n".join(json.dumps(r) for r in QA_ROWS) + "\n" + json.dumps({"expected_output": "missing input"})
    files = {"file": ("qa.jsonl", io.BytesIO(jsonl.encode()), "application/x-ndjson")}
    rep = await api.post("/api/v1/datasets/import", files=files, data={"name": "support-qa"})
    assert rep.status_code == 200, rep.text
    report = rep.json()
    assert report["total_rows"] == 5 and report["invalid_rows"] == 1 and report["row_errors"][0]["row"] == 5
    dataset_id = report["dataset_id"]
    prompt = await api.post("/api/v1/prompts", json={
        "name": "support-answer",
        "messages": [{"role": "system", "content": "Answer only from the context."},
                     {"role": "user", "content": "Context: {{context}}\nQuestion: {{question}}"}],
        "model_configuration": {"provider_connection_id": provider, "model": "mock-large", "temperature": 0},
    })
    assert prompt.status_code == 201, prompt.text
    return provider, dataset_id, prompt.json()["active_version"]["id"]


async def test_dataset_versions_and_export(api: ApiClient) -> None:
    _, dataset_id, _ = await _setup(api)
    ds = (await api.get(f"/api/v1/datasets/{dataset_id}")).json()
    assert ds["latest_version_number"] == 1 and ds["record_count"] == 5 and ds["valid_count"] == 4
    assert ds["stats"]["missing_reference_context"] == 1
    recs = (await api.get(f"/api/v1/datasets/{dataset_id}/records", params={"q": "invoices"})).json()
    assert recs["total"] == 1
    rid = recs["items"][0]["id"]
    v2 = await api.post(f"/api/v1/datasets/{dataset_id}/versions", json={
        "upserts": [{"record_id": rid, "input": {"question": "Who may see invoices?"}, "expected_output": "Owners."}],
        "deletes": [], "notes": "reword"})
    assert v2.status_code == 201 and v2.json()["version_number"] == 2
    # v1 is immutable
    v1 = (await api.get(f"/api/v1/datasets/{dataset_id}/records", params={"version": 1, "q": "invoices"})).json()
    assert v1["items"][0]["input"]["question"] == "Who can view invoices?"
    exported = (await api.get(f"/api/v1/datasets/{dataset_id}/export", params={"version": 2, "format": "jsonl"})).text
    assert "Who may see invoices?" in exported and len(exported.strip().splitlines()) == 5


async def test_upload_validation(api: ApiClient) -> None:
    bad = {"file": ("x.exe", io.BytesIO(b"MZ"), "application/octet-stream")}
    r = await api.post("/api/v1/datasets/import", files=bad, data={"name": "x"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "unsupported_file"
    csv_no_input = {"file": ("x.csv", io.BytesIO(b"question,answer\nq,a\n"), "text/csv")}
    r = await api.post("/api/v1/datasets/import", files=csv_no_input, data={"name": "x"})
    assert r.status_code == 422 and "input" in r.json()["error"]["message"]


async def test_prompt_versioning_diff_rollback_and_execute(api: ApiClient) -> None:
    provider, _, v1 = await _setup(api)
    r = await api.post("/api/v1/prompts/support-answer/versions", json={
        "messages": [{"role": "system", "content": "Answer only from the context. Be concise."},
                     {"role": "user", "content": "Context: {{context}}\nQuestion: {{question}}"}],
        "model_configuration": {"provider_connection_id": provider, "model": "mock-small", "temperature": 0}, "commit_message": "concise"})
    assert r.status_code == 201 and r.json()["version_number"] == 2 and r.json()["is_active"]
    same = await api.post("/api/v1/prompts/support-answer/versions", json={
        "messages": r.json()["messages"], "model_configuration": r.json()["model_configuration"]})
    assert same.status_code == 409  # no-op versions rejected
    diff = (await api.get("/api/v1/prompts/support-answer/diff", params={"from_version": 1, "to_version": 2})).json()
    assert diff["stats"] == {"added": 1, "removed": 1}
    assert {"key": "model", "from": "mock-large", "to": "mock-small"} in diff["config_changes"]
    rb = await api.post("/api/v1/prompts/support-answer/activate", json={"version_id": v1})
    assert rb.json()["active_version_number"] == 1 and rb.json()["latest_version_number"] == 2

    missing = await api.post("/api/v1/prompts/support-answer/execute", json={"variables": {"question": "q"}})
    assert missing.status_code == 422 and missing.json()["error"]["details"]["missing"] == ["context"]
    ex = await api.post("/api/v1/prompts/support-answer/execute", json={
        "variables": {"question": "How long do reset links last?", "context": "Reset links expire after 30 minutes."},
        "targets": [{"provider_connection_id": provider, "model": "mock-large"}, {"provider_connection_id": provider, "model": "mock-small"}]})
    assert ex.status_code == 200, ex.text
    results = ex.json()["results"]
    assert len(results) == 2 and all(x["simulated"] for x in results) and all(x["estimated_cost"] for x in results)
    # Executions are recorded as playground traces linked to the prompt version
    traces = (await api.get("/api/v1/traces", params={"source": "playground"})).json()
    assert traces["total"] == 2

    stream = await api.post("/api/v1/prompts/support-answer/execute/stream", json={
        "variables": {"question": "q", "context": "Reset links expire after 30 minutes."}})
    assert "event: delta" in stream.text and "event: done" in stream.text


async def test_evaluation_run_end_to_end_with_regression_and_alerts(api: ApiClient) -> None:
    provider, dataset_id, v1 = await _setup(api)
    rule = await api.post("/api/v1/alerts", json={"name": "Regression guard", "metric": "regression", "operator": "lt", "threshold": 0, "severity": "critical"})
    assert rule.status_code == 201
    metrics = [{"name": "token_f1", "threshold": 0.5}, {"name": "faithfulness"}, {"name": "unsupported_claims"}, {"name": "answer_relevance"},
               {"name": "semantic_similarity"}, {"name": "llm_judge"}]
    base = await api.post("/api/v1/evaluations", json={
        "name": "baseline", "dataset_id": dataset_id, "prompt_version_ids": [v1],
        "targets": [{"provider_connection_id": provider, "model": "mock-large"}], "metrics": metrics,
        "judge": {"provider_connection_id": provider, "model": "mock-large"}})
    assert base.status_code == 202, base.text
    base_id = base.json()["id"]
    await drain()
    run = (await api.get(f"/api/v1/evaluations/{base_id}")).json()
    assert run["status"] == "completed" and run["is_simulated"]
    assert run["total_items"] == 4 and run["completed_items"] == 4
    variant = next(iter(run["summary"]["variants"].values()))
    for m in ("token_f1", "faithfulness", "answer_relevance", "llm_judge"):
        assert variant["metrics"][m]["n"] == 4 and 0 <= variant["metrics"][m]["mean"] <= 1
    assert variant["cost"]["is_estimate"] and variant["latency_ms"]["p50"] > 0
    prog = (await api.get(f"/api/v1/evaluations/{base_id}/progress")).json()
    assert prog["percent"] == 100 and prog["pending"] == 0

    results = (await api.get(f"/api/v1/evaluations/{base_id}/results", params={"sort": "score", "direction": "asc", "include_messages": True})).json()
    assert results["total"] == 4
    first = results["items"][0]
    assert first["metric_results"]["llm_judge"]["details"]["simulated"] is True
    assert first["metric_results"]["token_f1"]["evaluator_version"] == "1.0.0"
    assert "Context:" in first["rendered_messages"][1]["content"]

    # Candidate: a weaker model -> expect regression vs baseline
    cand = await api.post("/api/v1/evaluations", json={
        "name": "candidate", "dataset_id": dataset_id, "prompt_version_ids": [v1], "baseline_run_id": base_id,
        "targets": [{"provider_connection_id": provider, "model": "mock-small"}], "metrics": metrics[:3],
        "regression": {"absolute": 0.0001, "percentage": 0.01}})
    cand_id = cand.json()["id"]
    await drain()
    cand_run = (await api.get(f"/api/v1/evaluations/{cand_id}")).json()
    assert cand_run["status"] == "completed"
    reg = cand_run["regression"]
    assert reg is not None and reg["baseline_run_id"] == base_id
    assert {c["metric"] for c in reg["comparisons"]} == {"token_f1", "faithfulness", "unsupported_claims"}
    if reg["regressed"]:
        alerts = (await api.get("/api/v1/alerts", params={"status": "open"})).json()
        assert alerts["total"] >= 1 and alerts["items"][0]["severity"] == "critical"
        ev = alerts["items"][0]["id"]
        assert (await api.post(f"/api/v1/alerts/{ev}/acknowledge")).json()["status"] == "acknowledged"
        assert (await api.post(f"/api/v1/alerts/{ev}/resolve")).json()["status"] == "resolved"

    notes = (await api.get("/api/v1/notifications")).json()
    assert any("Evaluation completed" in n["title"] for n in notes["items"])
    csv_export = (await api.get(f"/api/v1/evaluations/{base_id}/export", params={"format": "csv"})).text
    assert "metric:token_f1" in csv_export.splitlines()[0]


async def test_multi_model_comparison_and_experiments(api: ApiClient) -> None:
    provider, dataset_id, v1 = await _setup(api)
    exp = await api.post("/api/v1/experiments", json={
        "name": "model bake-off", "configuration": {
            "dataset_id": dataset_id, "prompt_version_ids": [v1],
            "targets": [{"provider_connection_id": provider, "model": "mock-large"}, {"provider_connection_id": provider, "model": "mock-small"}],
            "metrics": [{"name": "exact_match"}, {"name": "token_f1"}]}})
    assert exp.status_code == 201, exp.text
    exp_id = exp.json()["id"]
    await drain()
    rerun = await api.post(f"/api/v1/experiments/{exp_id}/runs", json={})
    assert rerun.status_code == 202 and rerun.json()["baseline_run_id"] is not None
    await drain()
    detail = (await api.get(f"/api/v1/experiments/{exp_id}")).json()
    assert detail["run_count"] == 2 and all(r["status"] == "completed" for r in detail["runs"])
    cmp = (await api.get(f"/api/v1/experiments/{exp_id}/compare")).json()
    assert len(cmp["rows"]) == 4 and len(cmp["history"]) == 2 and cmp["metrics"] == ["exact_match", "token_f1"]
    # Deterministic mock => identical reruns produce identical scores (reproducibility)
    by_run: dict[str, dict[str, float]] = {}
    for row in cmp["rows"]:
        by_run.setdefault(row["model"], {})[row["run_id"]] = row["metrics"]["token_f1"]
    for scores in by_run.values():
        assert len(set(scores.values())) == 1
    run_id = detail["runs"][0]["id"]
    side = (await api.get(f"/api/v1/evaluations/{run_id}/record-comparison", params={"metric": "token_f1"})).json()
    assert side["total"] == 4 and len(side["items"][0]["outputs"]) == 2


async def test_cancel_and_retry_failed(api: ApiClient) -> None:
    provider, dataset_id, v1 = await _setup(api)
    # A connection that always fails (mock fail_rate=1) -> all items fail, run marked failed, partial results kept
    bad = await api.post("/api/v1/providers", json={"name": "flaky", "provider": "mock", "default_model": "mock-small", "configuration": {"fail_rate": 1.0}})
    run = await api.post("/api/v1/evaluations", json={"name": "fails", "dataset_id": dataset_id, "prompt_version_ids": [v1],
                                                      "targets": [{"provider_connection_id": bad.json()["id"]}], "metrics": [{"name": "exact_match"}]})
    await drain()
    r = (await api.get(f"/api/v1/evaluations/{run.json()['id']}")).json()
    assert r["status"] == "failed" and r["failed_items"] == 4
    failed = (await api.get(f"/api/v1/evaluations/{r['id']}/results", params={"status": "failed"})).json()
    assert failed["items"][0]["error_details"]["category"] == "unavailable"
    # Fix the provider and retry failed items: they are re-executed (resume semantics)
    await api.patch(f"/api/v1/providers/{bad.json()['id']}", json={"configuration": {"fail_rate": 0}})
    assert (await api.post(f"/api/v1/evaluations/{r['id']}/retry-failed")).status_code == 200
    await drain()
    r2 = (await api.get(f"/api/v1/evaluations/{r['id']}")).json()
    assert r2["status"] == "completed" and r2["completed_items"] == 4 and r2["failed_items"] == 0


async def test_invalid_evaluation_requests(api: ApiClient) -> None:
    provider, dataset_id, v1 = await _setup(api)
    r = await api.post("/api/v1/evaluations", json={"name": "x", "dataset_id": dataset_id, "targets": [{"provider_connection_id": provider}], "metrics": [{"name": "nope"}]})
    assert r.status_code == 422 and "available" in r.json()["error"]["details"]
    r = await api.post("/api/v1/evaluations", json={"name": "x", "dataset_id": dataset_id, "targets": [{"provider_connection_id": provider}], "metrics": [{"name": "llm_judge"}]})
    assert r.status_code == 422


async def test_prompt_variables_must_match_dataset(api: ApiClient) -> None:
    """A prompt whose {{variables}} no record can fill is rejected before any model call is made."""
    provider, dataset_id, _ = await _setup(api)
    p = await api.post("/api/v1/prompts", json={"name": "chat-reply", "messages": [{"role": "user", "content": "Reply to: {{message}}"}]})
    assert p.status_code == 201
    r = await api.post("/api/v1/evaluations", json={
        "name": "mismatch", "dataset_id": dataset_id, "prompt_version_ids": [p.json()["active_version"]["id"]],
        "targets": [{"provider_connection_id": provider, "model": "mock-small"}], "metrics": [{"name": "token_f1"}]})
    assert r.status_code == 422, r.text
    err = r.json()["error"]
    assert err["code"] == "prompt_variables_unmatched"
    assert err["details"]["missing"] == ["message"] and "question" in err["details"]["available"]
    runs = (await api.get("/api/v1/evaluations")).json()
    assert runs["total"] == 0
