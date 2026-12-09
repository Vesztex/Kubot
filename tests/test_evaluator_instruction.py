from evaluator.instructions import (
    DEFAULT_EVALUATOR_POLICY,
    DEFAULT_EVALUATOR_TALKATIVENESS,
    EVALUATOR_OUTPUT_SCHEMA,
    EVALUATOR_TALKATIVENESS_BIAS,
    MAX_EVALUATOR_INSTRUCTION_LENGTH,
    apply_talkativeness_gate,
    build_evaluator_system_instruction,
    normalize_evaluator_policy,
    normalize_evaluator_talkativeness,
    talkativeness_bias,
)


def _expected_prompt(policy: str, talkativeness: int = DEFAULT_EVALUATOR_TALKATIVENESS) -> str:
    return f"{policy}\n{talkativeness_bias(talkativeness)}\n{EVALUATOR_OUTPUT_SCHEMA}"


def test_empty_policy_uses_default_and_appends_schema():
    prompt = build_evaluator_system_instruction("")
    assert prompt.startswith(DEFAULT_EVALUATOR_POLICY)
    assert "image:N" in DEFAULT_EVALUATOR_POLICY
    assert "messages.id" in DEFAULT_EVALUATOR_POLICY
    assert "target_id" in EVALUATOR_OUTPUT_SCHEMA
    assert EVALUATOR_OUTPUT_SCHEMA in prompt
    assert "【開口傾向：中】" in prompt
    assert prompt == _expected_prompt(DEFAULT_EVALUATOR_POLICY)


def test_custom_policy_is_prefixed_and_schema_is_locked():
    prompt = build_evaluator_system_instruction("氣氛鬆就 reply，唔好成日 silent。")
    assert prompt.startswith("氣氛鬆就 reply，唔好成日 silent。")
    assert EVALUATOR_OUTPUT_SCHEMA in prompt
    assert DEFAULT_EVALUATOR_POLICY not in prompt
    assert "【開口傾向：中】" in prompt


def test_talkativeness_bias_is_injected_before_schema():
    prompt = build_evaluator_system_instruction("", talkativeness=4)
    assert "【開口傾向：好盡】" in prompt
    assert prompt.index("【開口傾向：好盡】") < prompt.index(EVALUATOR_OUTPUT_SCHEMA)
    assert prompt == _expected_prompt(DEFAULT_EVALUATOR_POLICY, 4)


def test_pasted_full_prompt_does_not_duplicate_schema():
    assembled = f"{DEFAULT_EVALUATOR_POLICY}\n{EVALUATOR_OUTPUT_SCHEMA}"
    assert normalize_evaluator_policy(assembled) == ""
    custom = f"多啲插話。\n{EVALUATOR_OUTPUT_SCHEMA}"
    assert normalize_evaluator_policy(custom) == "多啲插話。"
    rebuilt = build_evaluator_system_instruction(custom, talkativeness=3)
    assert rebuilt.count(EVALUATOR_OUTPUT_SCHEMA) == 1
    assert "【開口傾向：多】" in rebuilt


def test_default_text_normalizes_to_empty():
    assert normalize_evaluator_policy(DEFAULT_EVALUATOR_POLICY) == ""
    assert normalize_evaluator_policy(f"  {DEFAULT_EVALUATOR_POLICY}  ") == ""


def test_policy_is_trimmed_and_truncated():
    assert normalize_evaluator_policy("  be chatty  ") == "be chatty"
    overflow = "x" * (MAX_EVALUATOR_INSTRUCTION_LENGTH + 25)
    assert len(normalize_evaluator_policy(overflow)) == MAX_EVALUATOR_INSTRUCTION_LENGTH


def test_normalize_talkativeness_clamps():
    assert normalize_evaluator_talkativeness(None) == DEFAULT_EVALUATOR_TALKATIVENESS
    assert normalize_evaluator_talkativeness("nope") == DEFAULT_EVALUATOR_TALKATIVENESS
    assert normalize_evaluator_talkativeness(-1) == 0
    assert normalize_evaluator_talkativeness(9) == 4
    assert normalize_evaluator_talkativeness("3") == 3


def test_apply_talkativeness_gate_demotes_low_reply_at_low_bands():
    assert apply_talkativeness_gate("reply", "low", talkativeness=0) == "silent"
    assert apply_talkativeness_gate("reply", "low", talkativeness=1) == "silent"
    assert apply_talkativeness_gate("reply", "high", talkativeness=0) == "reply"
    assert apply_talkativeness_gate("reply", "low", talkativeness=2) == "reply"
    assert apply_talkativeness_gate("silent", "low", talkativeness=0) == "silent"
    assert apply_talkativeness_gate("ask_clarify", "low", talkativeness=1) == "ask_clarify"
    assert apply_talkativeness_gate("react", "low", talkativeness=0) == "silent"
    assert apply_talkativeness_gate("react", "low", talkativeness=1) == "silent"
    assert apply_talkativeness_gate("react", "high", talkativeness=0) == "react"
    assert apply_talkativeness_gate("react", "low", talkativeness=2) == "react"


def test_all_bias_bands_defined():
    assert set(EVALUATOR_TALKATIVENESS_BIAS) == {0, 1, 2, 3, 4}
