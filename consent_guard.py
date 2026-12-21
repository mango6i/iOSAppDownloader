"""Disable automated agreement in a byte-pinned, local upstream source tree."""
from pathlib import Path
import hashlib


def harden_engine(root):
    base = Path(root) / "pkg" / "appstore"
    def load(name, sha):
        data = (base / name).read_bytes()
        if hashlib.sha256(data).hexdigest() != sha:
            raise ValueError("Unexpected consent guard source: " + name)
        return data.decode("utf-8")
    def save(name, s):
        (base / name).write_text(s, encoding="utf-8", newline="\n")
    p = load("appstore_purchase.go", "ba21c6c6a780236e7dc2ef532725fc2affab9d1be0ca86288f11dffd78fde99f")
    t = load("appstore_terms.go", "34c648ce45e616dfff0c130e3cb900c7e66cdd3d7f28bc18dd41173cc582764a")
    p = p.replace("storefrontRecovered, termsAccepted := false, false", "storefrontRecovered := false")
    i = p.index("\t\tif res.Data.JingleDocType")
    j = p.index("\n\t\tbreak", i)
    p = p[:i] + p[j:]
    i = p.index("\t\tif storefront := ")
    p = p[:i] + ('\t\tif res.Data.JingleDocType == "buyProductFailure" && res.Data.Action.Kind == "Goto"'
                 ' && terms.IsPageURL(res.Data.Action.URL) {\n\t\t\treturn errManualTerms\n\t\t}\n\n') + p[i:]
    i = t.index("func (t *appstore) acceptPurchaseTerms")
    j = t.index("func termsVersion", i)
    t = t[:i] + ('var errManualTerms = errors.New("manual App Store terms review required; open the official App Store. No terms were accepted")\n\n'
                 'func (t *appstore) acceptPurchaseTerms(Account, string) error { return errManualTerms }\n\n') + t[j:]
    if "t.acceptPurchaseTerms(" in p or "termsAccepted" in p or "t.sendTermsRequest(" in t:
        raise ValueError("Unexpected automatic acceptance path")
    save("appstore_purchase.go", p)
    save("appstore_terms.go", t)
