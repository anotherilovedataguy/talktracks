"""Writers turn insight records plus playbook entries into a draft.

Every writer returns the same shape, which the verifier checks:
  {"claims": [{"text", "ids"}], "questions": [...], "offers": [...], "avoid": [...], "kinds": [...]}

TemplateWriter is deterministic and needs no credentials. GeminiWriter calls Gemini on Vertex AI with a
response schema and low temperature; if it errors, the pipeline falls back to verified data points.
"""
import json

from .insights import claim_text


def _kinds(insights):
    out = []
    for i in insights:
        if i.kind not in out:
            out.append(i.kind)
    return out


class TemplateWriter:
    name = "template"
    model = "none"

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

    def _get_client(self):
        if self._client is None:
            from google import genai  # lazy import: pip install '.[gemini]'

            s = self._settings
            self._client = genai.Client(vertexai=True, project=s.gcp_project, location=s.gcp_location)
        return self._client

    def write(self, insights, playbooks):
        from google.genai import types

        kinds = _kinds(insights)
        prompt = PROMPT.format(
            records=json.dumps([i.to_dict() for i in insights], indent=1),
            playbook=json.dumps({k: playbooks["entries"][k] for k in kinds}, indent=1),
        )
        resp = self._get_client().models.generate_content(
            model=self.model,
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.1, response_mime_type="application/json", response_schema=RESPONSE_SCHEMA),
        )
        data = json.loads(resp.text)
        data["kinds"] = kinds
        return data


def get_writer(settings, override=None):
    name = override or settings.writer
    if name == "gemini":
        return GeminiWriter(settings)
    return TemplateWriter()
