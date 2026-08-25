import json

from xobpm.governance import GovernanceLedger, PatternClassifier

ledger = GovernanceLedger(classifier=PatternClassifier())
intent = "Generate Signature Bench (Diagnostic Variant): A specialized visual audit of the L0-L5 stack, focusing on asymmetries and named defects to facilitate operator decisions."
params = {"target_file": "docs/signature-bench-diagnostic.html", "variant": "diagnostic"}

result = ledger.process_and_journal(
    raw_intent=intent,
    parameters=params,
    source_id="operator://console"
)

print(json.dumps(result.to_dict(), indent=2))
