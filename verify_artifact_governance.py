import json

from xobpm.governance import PatternClassifier

classifier = PatternClassifier()
intent = "Generate Signature Bench Artifact: A read-only visual representation of the L0-L5 measurement stack, used for architecture verification and UX review."
params = {"target_file": "docs/signature-bench.html", "mode": "render"}

result = classifier.classify(
    raw_intent=intent,
    parameters=params,
    source_id="operator://console"
)

print(json.dumps(result.to_dict(), indent=2))
