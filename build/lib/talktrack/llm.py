"""Writers turn insight records plus playbook entries into a draft.

Every writer returns the same shape, which the verifier checks:
  {"claims": [{"text", "ids"}], "questions": [...], "offers": [...], "avoid": [...], "kinds": [...]}

TemplateWriter is deterministic and needs no credentials. GeminiWriter calls Gemini on Vertex AI with a
response schema and low temperature; if it errors, the pipeline falls back to verified data points.
"""
import json

from .insights import claim_text


class BudgetExceeded(RuntimeError):
    pass


class Budget:
    """Per-run cost cap for model calls: a maximum number of drafted items and of (estimated) tokens."""

    def __init__(self, max_items, max_tokens):
        self.max_items, self.max_tokens = max_items, max_tokens
        self.items = 0
        self.tokens = 0

    def start_item(self):
        if self.items >= self.max_items:
            raise BudgetExceeded(f"item cap reached ({self.max_items} per run)")
        self.items += 1

    def charge(self, tokens):
        if self.tokens + tokens > self.max_tokens:
            raise BudgetExceeded(f"token cap reached ({self.max_tokens} per run)")
        self.tokens += tokens

    def record(self, actual, estimated):
        """Replace an estimate with the real usage once the model answers."""
        self.tokens += actual - estimated


def _kinds(insights):
    out = []
    for i in insights:
        if i.kind not in out:
            out.append(i.kind)
    return out


class TemplateWriter:
    name = "template"
    model = "none"
    budget = None  # template drafting costs nothing, so it is never capped

    def write(self, insights, playbooks):
        kinds = _kinds(insights)
        e = playbooks["entries"]
        return {
            "claims": [{"text": claim_text(i), "ids": [i.id]} for i in insights],
            "questions": [q for k in kinds for q in e[k]["ask"]],
            "offers": [e[k]["offer"] for k in kinds],
            "avoid": [e[k]["avoid"] for k in kinds],
            "kinds": kinds,
        }


RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "claims": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"text": {"type": "string"}, "ids": {"type": "array", "items": {"type": "string"}}},
                "required": ["text", "ids"],
            },
        },
        "questions": {"type": "array", "items": {"type": "string"}},
        "offers": {"type": "array", "items": {"type": "string"}},
        "avoid": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["claims", "questions", "offers", "avoid"],
}

PROMPT = """You write short talk-track notes for a sales rep, from data records only.
Rules:
- One claim per insight record. Each claim must cite the record id in `ids`.
- Use only numbers, dates and quotes that appear in the records. Copy quotes exactly, in double quotes.
- Do not invent causes, advice or numbers. Match direction words to the sign of the change.
- `questions`, `offers`, `avoid` must be copied word for word from the playbook entries given.

RECORDS:
{records}

PLAYBOOK ENTRIES:
{playbook}
"""


class GeminiWriter:
    name = "gemini"

    def __init__(self, settings):
        self.model = settings.gemini_model
        self._settings = settings
        self._client = None
        self.budget = None
        self.max_output_tokens = settings.max_output_tokens_per_item

    def _get_client(self):
        if self._client is None:
            from google import genai  # lazy import: pip install '.[gemini]'

            s = self._settings
            self._client = genai.Client(vertexai=True, project=s.gcp_project, location=s.gcp_location)
        return self._client

    def _generate(self, prompt):
        """The only place that touches the SDK, so everything else is testable without it."""
        from google.genai import types

        return self._get_client().models.generate_content(
            model=self.model,
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.1, response_mime_type="application/json", response_schema=RESPONSE_SCHEMA,
                max_output_tokens=self.max_output_tokens),
        )

    def write(self, insights, playbooks):
        kinds = _kinds(insights)
        prompt = PROMPT.format(
            records=json.dumps([i.to_dict() for i in insights], indent=1),
            playbook=json.dumps({k: playbooks["entries"][k] for k in kinds}, indent=1),
        )
        est_in = len(prompt) // 4 + 1
        if self.budget is not None:
            self.budget.charge(est_in + self.max_output_tokens)  # worst case, checked before the call is made
        resp = self._generate(prompt)
        usage = getattr(resp, "usage_metadata", None)
        if self.budget is not None and usage is not None:
            actual = (getattr(usage, "prompt_token_count", 0) or 0) + (getattr(usage, "candidates_token_count", 0) or 0)
            self.budget.record(actual, est_in + self.max_output_tokens)
        data = json.loads(resp.text)
        data["kinds"] = kinds
        return data


def get_writer(settings, override=None):
    name = override or settings.writer
    if name == "gemini":
        return GeminiWriter(settings)
    return TemplateWriter()
