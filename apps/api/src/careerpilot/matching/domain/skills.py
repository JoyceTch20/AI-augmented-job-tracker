"""A curated skill list: canonical names, aliases (English and French) and families.

Two skills in the same family are *transferable* (MySQL for PostgreSQL, Vue for React). Some
skills imply others (FastAPI implies Python): having the first counts as having the second.
Detection is by whole-word alias match on accent-folded text, so it is explainable: every
detected skill points at the words that triggered it. See ADR-0013 for why this replaces
embeddings at this stage.
"""

import re
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Skill:
    name: str  # canonical, as shown to the user
    family: str
    aliases: tuple[str, ...] = ()
    implies: tuple[str, ...] = ()  # canonical names


def _s(name: str, family: str, *aliases: str, implies: tuple[str, ...] = ()) -> Skill:
    return Skill(name, family, aliases, implies)


SKILLS: tuple[Skill, ...] = (
    # Programming languages
    _s("Python", "programming language", "python3"),
    _s("Java", "programming language", "java 8", "java 11", "java 17", "java 21"),
    _s("Kotlin", "programming language"),
    _s("Scala", "programming language"),
    _s("Go", "programming language", "golang"),  # bare "Go" is matched case-sensitively
    _s("Rust", "programming language"),
    _s("C", "programming language"),  # case-sensitive only
    _s("C++", "programming language", "cpp"),
    _s("C#", "programming language", "csharp", "c sharp"),
    _s("Ruby", "programming language"),
    _s("PHP", "programming language"),
    _s("Elixir", "programming language"),
    _s("JavaScript", "programming language", "javascript", "js", "ecmascript", "es6"),
    _s("TypeScript", "programming language", "ts", implies=("JavaScript",)),
    _s("R", "programming language"),  # case-sensitive only
    _s("Bash", "programming language", "shell scripting", "shell"),
    # Front end
    _s("React", "frontend framework", "react.js", "reactjs", implies=("JavaScript",)),
    _s("Vue.js", "frontend framework", "vuejs", "vue 3", "vue2", "vue3", implies=("JavaScript",)),
    _s("Angular", "frontend framework", "angularjs", implies=("TypeScript",)),
    _s("Svelte", "frontend framework", "sveltekit", implies=("JavaScript",)),
    _s("Next.js", "frontend framework", "nextjs", "next js", implies=("React",)),
    _s("HTML", "web markup", "html5"),
    _s("CSS", "web markup", "css3", "sass", "scss"),
    _s("Tailwind CSS", "web markup", "tailwind", "tailwindcss", implies=("CSS",)),
    # Back end
    _s("Django", "backend framework", implies=("Python",)),
    _s("Flask", "backend framework", implies=("Python",)),
    _s("FastAPI", "backend framework", implies=("Python",)),
    _s("Spring", "backend framework", "spring boot", "springboot", implies=("Java",)),
    _s("Node.js", "backend framework", "nodejs", "node js", "node", implies=("JavaScript",)),
    _s("Express.js", "backend framework", "expressjs", implies=("Node.js",)),
    _s("Ruby on Rails", "backend framework", "rails", "ror", implies=("Ruby",)),
    _s("Laravel", "backend framework", "symfony", implies=("PHP",)),
    _s(".NET", "backend framework", "dotnet", "asp.net", ".net core", implies=("C#",)),
    # Mobile
    _s("Swift", "mobile", "swiftui"),
    _s("iOS", "mobile", "ios development"),
    _s("Android", "mobile", "android development"),
    _s("React Native", "mobile", implies=("React",)),
    _s("Flutter", "mobile", "dart"),
    # Relational databases
    _s("SQL", "relational database", "t-sql", "pl/sql", "plsql"),
    _s("PostgreSQL", "relational database", "postgres", "postgresql", "psql", implies=("SQL",)),
    _s("MySQL", "relational database", "mariadb", implies=("SQL",)),
    _s("SQL Server", "relational database", "mssql", "ms sql", implies=("SQL",)),
    _s("Oracle Database", "relational database", "oracle db", "oracle", implies=("SQL",)),
    _s("SQLite", "relational database", implies=("SQL",)),
    # Other data stores
    _s("MongoDB", "nosql database", "mongo"),
    _s("Redis", "nosql database"),
    _s("Cassandra", "nosql database"),
    _s("DynamoDB", "nosql database"),
    _s("Elasticsearch", "search engine", "elastic search", "opensearch", "elk"),
    # Data engineering
    _s("Apache Spark", "data processing", "spark", "pyspark"),
    _s("Kafka", "data processing", "apache kafka"),
    _s("Airflow", "data orchestration", "apache airflow"),
    _s("dbt", "data orchestration", "data build tool"),
    _s("Hadoop", "data processing", "hdfs", "hive"),
    _s("Snowflake", "data warehouse"),
    _s("BigQuery", "data warehouse", "big query"),
    _s("Databricks", "data warehouse"),
    _s("Redshift", "data warehouse", "amazon redshift"),
    _s("ETL", "data orchestration", "elt", "data pipelines", "data pipeline"),
    # Data science and ML
    _s("Machine learning", "machine learning", "ml", "apprentissage automatique"),
    _s("Deep learning", "machine learning", "neural networks", implies=("Machine learning",)),
    _s("PyTorch", "ml framework", implies=("Machine learning", "Python")),
    _s("TensorFlow", "ml framework", "keras", implies=("Machine learning",)),
    _s("scikit-learn", "ml framework", "sklearn", "scikit learn", implies=("Machine learning",)),
    _s("pandas", "data analysis library", implies=("Python",)),
    _s("NumPy", "data analysis library", "numpy", implies=("Python",)),
    _s("NLP", "machine learning", "natural language processing", implies=("Machine learning",)),
    _s("Computer vision", "machine learning", "vision par ordinateur"),
    _s("LLM", "machine learning", "llms", "large language models", "generative ai", "genai"),
    _s("Statistics", "statistics", "statistical analysis", "statistiques", "statistique"),
    # Business intelligence
    _s("Power BI", "business intelligence", "powerbi"),
    _s("Tableau", "business intelligence"),
    _s("Looker", "business intelligence", "looker studio"),
    _s("Excel", "spreadsheet", "microsoft excel", "ms excel", "vba"),
    # Cloud
    _s("AWS", "cloud platform", "amazon web services", "ec2", "s3", "lambda"),
    _s("Azure", "cloud platform", "microsoft azure"),
    _s("Google Cloud", "cloud platform", "gcp", "google cloud platform"),
    # DevOps
    _s("Docker", "containers", "containerization", "conteneurisation"),
    _s("Kubernetes", "containers", "k8s", "eks", "gke", "aks", implies=("Docker",)),
    _s("Terraform", "infrastructure as code", "infrastructure as code", "iac"),
    _s("Ansible", "infrastructure as code"),
    _s("CI/CD", "ci/cd", "ci cd", "continuous integration", "continuous delivery"),
    _s("Jenkins", "ci/cd", implies=("CI/CD",)),
    _s("GitHub Actions", "ci/cd", implies=("CI/CD",)),
    _s("GitLab CI", "ci/cd", "gitlab-ci", implies=("CI/CD",)),
    _s("Linux", "operating system", "unix", "debian", "ubuntu"),
    _s("Git", "version control", "github", "gitlab", "bitbucket"),
    # Practices and architecture
    _s("REST APIs", "api design", "restful", "rest api", "rest apis", "api rest", "apis rest"),
    _s("GraphQL", "api design"),
    _s("Microservices", "architecture", "microservice", "micro-services", "microservices"),
    _s(
        "Automated testing",
        "testing",
        "unit testing",
        "unit tests",
        "tdd",
        "pytest",
        "jest",
        "tests unitaires",
        "test automation",
    ),
    _s("Agile", "agile methods", "agile methodologies", "methodes agiles", "kanban"),
    _s("Scrum", "agile methods", implies=("Agile",)),
    # Security
    _s(
        "Cybersecurity",
        "security",
        "cyber security",
        "cybersecurite",
        "information security",
        "securite informatique",
    ),
    _s("Penetration testing", "security", "pentest", "pentesting", implies=("Cybersecurity",)),
    # Product, project, design
    _s(
        "Project management",
        "management",
        "gestion de projet",
        "gestion de projets",
        "project manager",
    ),
    _s("Product management", "management", "product owner", "product manager"),
    _s("Jira", "management tools", "confluence"),
    _s("Figma", "design tools", "sketch"),
    _s("UX design", "design", "user experience", "ux research", "ux"),
    _s("UI design", "design", "user interface design", "ui"),
    _s("Adobe Creative Suite", "design tools", "photoshop", "illustrator", "indesign"),
    # Marketing and sales
    _s("SEO", "digital marketing", "search engine optimization", "referencement naturel"),
    _s("SEA", "digital marketing", "google ads", "sem", "paid search"),
    _s("Content marketing", "digital marketing", "marketing de contenu", "copywriting"),
    _s("Social media", "digital marketing", "social media marketing", "reseaux sociaux"),
    _s("CRM", "crm", "customer relationship management"),
    _s("Salesforce", "crm", implies=("CRM",)),
    _s("HubSpot", "crm", implies=("CRM",)),
    _s("Business development", "sales", "developpement commercial", "new business"),
    _s("Account management", "sales", "key account management", "gestion de comptes"),
    # Finance
    _s(
        "Financial analysis",
        "finance",
        "analyse financiere",
        "financial modelling",
        "financial modeling",
    ),
    _s("Accounting", "finance", "comptabilite", "ifrs", "us gaap"),
    _s("SAP", "erp", "sap s/4hana", "s/4hana"),
)

BY_NAME: dict[str, Skill] = {s.name: s for s in SKILLS}

# Names that are also ordinary words ("you excel at", "Go to", "R&D", French "tableau de bord"):
# matched case-sensitively on the original text only, with guards. Their other aliases
# ("golang", "ms excel", "spring boot") are matched normally. Words like "node" or "spark" are
# accepted risks: postings rarely use them in another sense.
_CASE_SENSITIVE = {
    "C": re.compile(r"(?<![\w+#/.-])C(?![\w+#&'-])(?!\s*(?:level|suite|-level))"),
    "R": re.compile(r"(?<![\w&/.-])R(?![\w&'+-])"),
    "Go": re.compile(r"(?<![\w.-])Go(?![\w-])(?!\s+(?:to|ahead|live|beyond|further|above|the)\b)"),
    "Excel": re.compile(r"(?<![\w-])Excel(?![\w-])"),
    "Spring": re.compile(r"(?<![\w-])Spring(?![\w-])(?!\s+(?:19|20)\d\d)"),
    "Tableau": re.compile(r"(?<![\w-])Tableau(?![\w-])(?!\s+de\b)"),
    "Swift": re.compile(r"(?<![\w-])Swift(?![\w-])"),
}
_CASE_SENSITIVE_ONLY = {"go", "c", "r", "excel", "spring", "tableau", "swift"}


def fold(text: str | None) -> str:
    """Lowercase, accents removed, keeps the symbols skill names use (+ # . / -)."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold()
    return re.sub(r"[^a-z0-9+#./\-\n]+", " ", text)


def _pattern(alias: str) -> re.Pattern[str]:
    escaped = re.escape(fold(alias).strip()).replace(r"\ ", r"[\s\-]+")
    return re.compile(rf"(?<![a-z0-9+#])(?<![a-z0-9]\.){escaped}(?![a-z0-9+#])(?!\.[a-z0-9])")


_PATTERNS: list[tuple[re.Pattern[str], str]] = []
for _skill in SKILLS:
    for _alias in {_skill.name, *_skill.aliases}:
        if fold(_alias).strip() in _CASE_SENSITIVE_ONLY:
            continue
        _PATTERNS.append((_pattern(_alias), _skill.name))


def find_skills(text: str | None) -> set[str]:
    """Canonical names of the skills the text mentions."""
    if not text:
        return set()
    folded = fold(text)
    found = {name for pattern, name in _PATTERNS if pattern.search(folded)}
    found.update(name for name, pattern in _CASE_SENSITIVE.items() if pattern.search(text))
    return found


_EXACT: dict[str, str] = {
    fold(alias).strip(): skill.name for skill in SKILLS for alias in (skill.name, *skill.aliases)
}


def canonical(name: str) -> str | None:
    """The canonical skill for a name the user typed ("postgres" -> "PostgreSQL").

    A whole name is unambiguous, so "excel" or "go" typed as a skill counts, case ignored.
    """
    exact = _EXACT.get(fold(name).strip())
    if exact:
        return exact
    hits = find_skills(name)
    if not hits:
        return None
    # Prefer the most specific hit: "React Native" over "React" for "react native".
    return max(hits, key=lambda n: (len(BY_NAME[n].name), n))


def with_implied(names: set[str]) -> set[str]:
    """Add what the skills imply, transitively (Next.js -> React -> JavaScript)."""
    result = set(names)
    pending = list(names)
    while pending:
        skill = BY_NAME.get(pending.pop())
        for implied in skill.implies if skill else ():
            if implied not in result:
                result.add(implied)
                pending.append(implied)
    return result


def family(name: str) -> str | None:
    skill = BY_NAME.get(name)
    return skill.family if skill else None
