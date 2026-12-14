"""Read-only access to the clinical record in the FHIR R4 bundle."""

import json
from pathlib import Path

DEFAULT_BUNDLE = Path(__file__).resolve().parent.parent / "data" / "clinic_bundle.json"


def _ref_id(ref):
    return ref["reference"].split("/")[1]


def _person_name(name, with_prefix=False):
    parts = (name.get("prefix", []) if with_prefix else []) + name.get("given", []) + [name.get("family", "")]
    return " ".join(p for p in parts if p)


class FhirRecord:
    def __init__(self, bundle_path=DEFAULT_BUNDLE):
        bundle = json.loads(Path(bundle_path).read_text(encoding="utf-8"))
        self.by_type = {}
        for entry in bundle["entry"]:
            r = entry["resource"]
            self.by_type.setdefault(r["resourceType"], {})[r["id"]] = r

    def _resources(self, kind):
        return self.by_type.get(kind, {}).values()

    def practitioner_name(self, practitioner_id):
        p = self.by_type.get("Practitioner", {}).get(practitioner_id)
        return _person_name(p["name"][0], with_prefix=True) if p else practitioner_id

    def practitioners(self):
        return {pid: self.practitioner_name(pid) for pid in self.by_type.get("Practitioner", {})}

    def patient_name(self, patient_id):
        p = self.by_type.get("Patient", {}).get(patient_id)
        return _person_name(p["name"][0]) if p else None

    def all_patient_names(self):
        return {pid: self.patient_name(pid) for pid in self.by_type.get("Patient", {})}

    def patient_summary(self, patient_id):
        p = self.by_type["Patient"][patient_id]
        comm = p.get("communication") or [{}]
        gp = p.get("generalPractitioner") or []
        usual = _ref_id(gp[0]) if gp else None
        return {
            "name": _person_name(p["name"][0]),
            "preferred_language": comm[0].get("language", {}).get("text", "unknown"),
            "usual_doctor_id": usual,
            "usual_doctor": self.practitioner_name(usual) if usual else None,
        }

    def lab_status(self, patient_id):
        """Status only. A result without valueQuantity is pending; values are never returned."""
        out = []
        for o in self._resources("Observation"):
            if _ref_id(o["subject"]) != patient_id:
                continue
            coding = o["code"]["coding"][0]
            available = o.get("status") in ("final", "amended", "corrected") and "valueQuantity" in o
            out.append({
                "test": coding.get("display", coding.get("code")),
                "loinc": coding.get("code"),
                "taken_on": o.get("effectiveDateTime"),
                "status": "available" if available else "pending",
            })
        return sorted(out, key=lambda x: x["taken_on"] or "")

    def lab_values(self, patient_id):
        return [str(o["valueQuantity"]["value"]) for o in self._resources("Observation")
                if _ref_id(o["subject"]) == patient_id and "valueQuantity" in o]

    def active_medications(self, patient_id):
        return [{"medication": m["medicationCodeableConcept"]["text"], "authored_on": m.get("authoredOn")}
                for m in self._resources("MedicationRequest")
                if _ref_id(m["subject"]) == patient_id and m.get("status") == "active"]
