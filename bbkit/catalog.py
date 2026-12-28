from __future__ import annotations

import re
from dataclasses import dataclass


def go(path: str) -> dict:
    return {"kind": "go", "path": path}


def pip(package: str) -> dict:
    return {"kind": "pip", "package": package}


def cargo(crate: str) -> dict:
    return {"kind": "cargo", "crate": crate}


def system(**packages) -> dict:
    return {"kind": "system", "packages": packages}


def release(repo: str, asset: str, binary: str | None = None) -> dict:
    method = {"kind": "release", "repo": repo, "asset": asset}
    if binary:
        method["binary"] = binary
    return method


@dataclass(frozen=True)
class Tool:
    name: str
    category: str
    description: str
    methods: tuple
    tags: tuple = ()


CATEGORIES = {
    "recon": "Subdomain & DNS discovery",
    "probe": "HTTP probing & fingerprinting",
    "urls": "URL collection, crawling & mining",
    "fuzz": "Content discovery & fuzzing",
    "vuln": "Vulnerability scanning & validation",
    "network": "Port scanning & network mapping",
    "utils": "Helpers",
}
CATEGORY_ORDER = list(CATEGORIES)

TOOLS = [
    # ---------------- recon ----------------
    Tool(
        "subfinder",
        "recon",
        "Passive subdomain enumeration",
        (go("github.com/projectdiscovery/subfinder/v2/cmd/subfinder@latest"),
         release("projectdiscovery/subfinder", "subfinder_*_{goos}_{goarch}.zip")),
    ),
    Tool(
        "assetfinder",
        "recon",
        "Find domains related to a target",
        (go("github.com/tomnomnom/assetfinder@latest"),),
    ),
    Tool(
        "amass",
        "recon",
        "OWASP Amass deep attack-surface mapping (heavy)",
        (go("github.com/owasp-amass/amass/v4/...@master"),),
    ),
    Tool(
        "dnsx",
        "recon",
        "Fast DNS toolkit: resolve, brute-force, wildcard detect",
        (go("github.com/projectdiscovery/dnsx/cmd/dnsx@latest"),
         release("projectdiscovery/dnsx", "dnsx_*_{goos}_{goarch}.zip")),
    ),
    Tool(
        "tlsx",
        "recon",
        "TLS grabbing, SAN harvesting, certificate info",
        (go("github.com/projectdiscovery/tlsx/cmd/tlsx@latest"),
         release("projectdiscovery/tlsx", "tlsx_*_{goos}_{goarch}.zip")),
    ),
    Tool(
        "cdncheck",
        "recon",
        "Identify CDN/WAF IP ranges",
        (go("github.com/projectdiscovery/cdncheck/cmd/cdncheck@latest"),
         release("projectdiscovery/cdncheck", "cdncheck_*_{goos}_{goarch}.zip")),
    ),
    Tool(
        "alterx",
        "recon",
        "Generate subdomain permutations from known names",
        (go("github.com/projectdiscovery/alterx/cmd/alterx@latest"),
         release("projectdiscovery/alterx", "alterx_*_{goos}_{goarch}.zip")),
    ),
    Tool(
        "uncover",
        "recon",
        "Query Shodan/Censys/Fofa/Quake via ProjectDiscovery API keys",
        (go("github.com/projectdiscovery/uncover/cmd/uncover@latest"),
         release("projectdiscovery/uncover", "uncover_*_{goos}_{goarch}.zip")),
    ),
    # ---------------- probe ----------------
    Tool(
        "httpx",
        "probe",
        "Fast HTTP probe: status, title, tech, screenshots",
        (go("github.com/projectdiscovery/httpx/cmd/httpx@latest"),
         release("projectdiscovery/httpx", "httpx_*_{goos}_{goarch}.zip")),
    ),
    Tool(
        "httprobe",
        "probe",
        "Take a list of domains and probe for working HTTP(S)",
        (go("github.com/tomnomnom/httprobe@latest"),),
    ),
    # ---------------- urls ----------------
    Tool(
        "katana",
        "urls",
        "Next-gen crawling and JS-aware URL discovery",
        (go("github.com/projectdiscovery/katana/cmd/katana@latest"),
         release("projectdiscovery/katana", "katana_*_{goos}_{goarch}.zip")),
    ),
    Tool(
        "gau",
        "urls",
        "Fetch known URLs from Wayback, Common Crawl, AlienVault OTX",
        (go("github.com/lc/gau/v2/cmd/gau@latest"),),
    ),
    Tool(
        "waybackurls",
        "urls",
        "Fetch URLs from the Wayback Machine",
        (go("github.com/tomnomnom/waybackurls@latest"),),
    ),
    Tool(
        "waymore",
        "urls",
        "Wayback + Common Crawl URL/links grabber (Python)",
        (pip("waymore"),),
    ),
    Tool(
        "hakrawler",
        "urls",
        "Fast web crawler for endpoints and JS files",
        (go("github.com/hakluke/hakrawler@latest"),),
    ),
    Tool(
        "urlfinder",
        "urls",
        "Passive URL discovery from public sources",
        (go("github.com/projectdiscovery/urlfinder/cmd/urlfinder@latest"),
         release("projectdiscovery/urlfinder", "urlfinder_*_{goos}_{goarch}.zip")),
    ),
    Tool(
        "qsreplace",
        "urls",
        "Replace query-string values with a payload",
        (go("github.com/tomnomnom/qsreplace@latest"),),
    ),
    Tool(
        "unfurl",
        "urls",
        "Parse URLs: domains, paths, keys, extensions",
        (go("github.com/tomnomnom/unfurl@latest"),),
    ),
    Tool(
        "gf",
        "urls",
        "Grep patterns (SSRF, XSS, SQLi...) over URLs",
        (go("github.com/tomnomnom/gf@latest"),),
    ),
    Tool(
        "meg",
        "urls",
        "Fetch many paths against many hosts",
        (go("github.com/tomnomnom/meg@latest"),),
    ),
    # ---------------- fuzz ----------------
    Tool(
        "ffuf",
        "fuzz",
        "Blazing-fast web fuzzer (dirs, params, vhosts)",
        (go("github.com/ffuf/ffuf/v2@latest"),
         release("ffuf/ffuf", "ffuf_*_{goos}_{goarch}.tar.gz", binary="ffuf")),
    ),
    Tool(
        "gobuster",
        "fuzz",
        "Directory/DNS/vhost brute-forcer",
        (go("github.com/OJ/gobuster/v3@latest"),
         system(apt="gobuster", brew="gobuster", pkg="gobuster")),
    ),
    Tool(
        "feroxbuster",
        "fuzz",
        "Recursive content discovery in Rust",
        (cargo("feroxbuster"), system(brew="feroxbuster", apt="feroxbuster")),
    ),
    Tool(
        "dirsearch",
        "fuzz",
        "Web path scanner with smart recursion",
        (pip("dirsearch"),),
    ),
    Tool(
        "dirb",
        "fuzz",
        "Classic directory brute-forcer",
        (system(apt="dirb"),),
    ),
    # ---------------- vuln ----------------
    Tool(
        "nuclei",
        "vuln",
        "Template-based vulnerability scanner (CVE, exposures, misconfig)",
        (go("github.com/projectdiscovery/nuclei/v3/cmd/nuclei@latest"),
         release("projectdiscovery/nuclei", "nuclei_*_{goos}_{goarch}.zip")),
    ),
    Tool(
        "dalfox",
        "vuln",
        "XSS scanner & parameter analysis",
        (go("github.com/hahwul/dalfox/v2@latest"),),
    ),
    Tool(
        "sqlmap",
        "vuln",
        "SQL injection detection & exploitation",
        (pip("sqlmap"), system(apt="sqlmap", brew="sqlmap", pkg="sqlmap")),
    ),
    Tool(
        "arjun",
        "vuln",
        "HTTP parameter discovery",
        (pip("arjun"),),
    ),
    Tool(
        "wafw00f",
        "vuln",
        "WAF fingerprinting",
        (pip("wafw00f"),),
    ),
    Tool(
        "nikto",
        "vuln",
        "Web server misconfiguration scanner",
        (system(apt="nikto", brew="nikto"),),
    ),
    Tool(
        "whatweb",
        "vuln",
        "Web technology fingerprinting",
        (system(apt="whatweb", brew="whatweb", dnf="whatweb"),),
    ),
    Tool(
        "interactsh-client",
        "vuln",
        "OOB interaction client for blind SSRF/XSS/XXE",
        (go("github.com/projectdiscovery/interactsh/cmd/interactsh-client@latest"),
         release("projectdiscovery/interactsh", "interactsh-client_*_{goos}_{goarch}.zip", binary="interactsh-client")),
    ),
    Tool(
        "notify",
        "vuln",
        "Stream tool output to Slack/Discord/Telegram/webhooks",
        (go("github.com/projectdiscovery/notify/cmd/notify@latest"),
         release("projectdiscovery/notify", "notify_*_{goos}_{goarch}.zip")),
    ),
    Tool(
        "trufflehog",
        "vuln",
        "Find leaked credentials in git, filesystems, URLs",
        (go("github.com/trufflesecurity/trufflehog/v3@latest"),
         release("trufflesecurity/trufflehog", "trufflehog_*_{goos}_{goarch}.tar.gz")),
    ),
    Tool(
        "gitleaks",
        "vuln",
        "Secret scanning for git repos",
        (go("github.com/gitleaks/gitleaks/v8@latest"),
         release("gitleaks/gitleaks", "gitleaks_*_{goos}_{goarch}.tar.gz")),
    ),
    # ---------------- network ----------------
    Tool(
        "nmap",
        "network",
        "Port scanning & service detection",
        (system(apt="nmap", dnf="nmap", pacman="nmap", apk="nmap", pkg="nmap",
                brew="nmap", winget="Insecure.Nmap", choco="nmap", scoop="nmap"),),
    ),
    Tool(
        "masscan",
        "network",
        "Internet-scale port scanner",
        (system(apt="masscan", dnf="masscan", pacman="masscan", brew="masscan"),),
    ),
    Tool(
        "naabu",
        "network",
        "Fast SYN/CONNECT port scanner",
        (go("github.com/projectdiscovery/naabu/v2/cmd/naabu@latest"),
         release("projectdiscovery/naabu", "naabu_*_{goos}_{goarch}.zip")),
    ),
    # ---------------- utils ----------------
    Tool(
        "jq",
        "utils",
        "JSON processor",
        (system(apt="jq", dnf="jq", pacman="jq", apk="jq", pkg="jq", brew="jq",
                winget="jqlang.jq", choco="jq", scoop="jq"),),
    ),
]

TOOL_MAP = {tool.name: tool for tool in TOOLS}

# Tool names that commonly collide with unrelated binaries of the same name.
# ``httpx`` is the worst offender: the Python HTTP client ships a CLI called httpx
# that shadows ProjectDiscovery's Go binary. We detect script shims and ignore them.
SHADOW_RISK = {"httpx": "python httpx CLI"}


def is_shadowed(name: str, path: str) -> bool:
    if name not in SHADOW_RISK:
        return False
    try:
        with open(path, "rb") as fh:
            head = fh.read(64)
    except OSError:
        return False
    return head.startswith(b"#!") or head.startswith(b"import ")


def get(name: str):
    return TOOL_MAP.get(name)


def by_category(category: str):
    return [t for t in TOOLS if t.category == category]


def method_kinds(tool: Tool):
    return [m["kind"] for m in tool.methods]


def asset_regex(template: str, goos: str, goarch: str):
    pattern = template.replace("{goos}", goos).replace("{goarch}", goarch)
    escaped = re.escape(pattern).replace(r"\*", ".*")
    return re.compile("^" + escaped + "$", re.IGNORECASE)
