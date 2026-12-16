"""Neutrale Kurzbefehlsvorlage. Auf macOS mit --sign für den Import signieren."""
import argparse
import plistlib
import subprocess
import tempfile
import uuid
from pathlib import Path


def build():
    actions = []

    def action(kind, name, **params):
        key = str(uuid.uuid5(uuid.NAMESPACE_URL, "zeiterfassung/watch/" + name)).upper()
        params.update(UUID=key, CustomOutputName=name)
        actions.append({"WFWorkflowActionIdentifier": "is.workflow.actions." + kind,
                        "WFWorkflowActionParameters": params})
        return {"Type": "ActionOutput", "OutputName": name, "OutputUUID": key}

    def ref(output):
        return {"WFSerializationType": "WFTextTokenAttachment", "Value": output}

    def text(value):
        data = {"string": value} if isinstance(value, str) else {
            "string": "\ufffc", "attachmentsByRange": {"{0, 1}": value}}
        return {"WFSerializationType": "WFTextTokenString", "Value": data}

    def get(output, key):
        return action("getvalueforkey", key, WFInput=ref(output), WFDictionaryKey=key,
                      WFGetDictionaryValueType="Value")

    setup = action("gettext", "Einrichtung", WFTextActionText="")
    config = action("detect.dictionary", "Zugang", WFInput=ref(setup))
    url, auth = get(config, "Adresse"), get(config, "Zugangsschlüssel")
    headers = {"WFSerializationType": "WFDictionaryFieldValue",
               "Value": {"WFDictionaryFieldValueItems": [
                   {"WFItemType": 0, "WFKey": text("Authorization"), "WFValue": text(auth)}]}}
    response = action("downloadurl", "Antwort", WFURL=text(url), WFHTTPMethod="POST",
                      WFHTTPBodyType="JSON", WFHTTPHeaders=headers)
    action("showresult", "Anzeige", Text=text(response))
    return {
        "WFWorkflowName": "Stempeln",
        "WFWorkflowClientVersion": "2600",
        "WFWorkflowMinimumClientVersion": 900,
        "WFWorkflowMinimumClientVersionString": "900",
        "WFWorkflowIcon": {"WFWorkflowIconStartColor": 4292093695, "WFWorkflowIconGlyphNumber": 61440},
        "WFWorkflowTypes": ["Watch", "WFWorkflowTypeShowInSearch"],
        "WFWorkflowInputContentItemClasses": [], "WFWorkflowOutputContentItemClasses": [],
        "WFWorkflowImportQuestions": [{
            "ActionIndex": 0, "Category": "Parameter", "ParameterKey": "WFTextActionText",
            "Text": "Persönlichen Einrichtungsschlüssel aus der Zeiterfassung hier einfügen.",
            "DefaultValue": ""}],
        "WFWorkflowActions": actions,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sign", action="store_true", help="Leere Vorlage über Apple signieren")
    args = parser.parse_args()
    payload = plistlib.dumps(build(), fmt=plistlib.FMT_BINARY)
    if args.sign:
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "Stempeln.shortcut"
            source.write_bytes(payload)
            signed = Path(folder) / "signed.shortcut"
            subprocess.run(["shortcuts", "sign", "--mode", "anyone", "--input", str(source),
                            "--output", str(signed)], check=True, timeout=90)
            data = signed.read_bytes()
            if not data.startswith(b"AEA1"):
                raise ValueError("Keine signierte Kurzbefehlsdatei erhalten")
            target = Path(__file__).resolve().parents[1] / "app" / "static" / "Stempeln.shortcut"
            target.write_bytes(data)
    else:
        Path("Stempeln.unsigned.shortcut").write_bytes(payload)
