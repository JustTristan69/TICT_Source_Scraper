"""
Content extraction and TICT schema mapping.

Transforms raw HTML (or CloakBrowser-rendered content) into validated records
for TICT collections (categories, branches, courses, coursesSections).
Includes universal extraction heuristics, full-page text normalization,
identifier/collection detection, and schema validation helpers.
"""

import hashlib
import json
import re
from datetime import datetime, timezone
from typing import Any, Dict, List, Literal, Optional, Type
from urllib.parse import unquote, urlparse

from bs4 import BeautifulSoup
from pydantic import BaseModel, ConfigDict, Field, ValidationError


# Supported TICT knowledge collections.
TARGET_COLLECTIONS = ("categories", "branches", "courses", "coursesSections", "sources")


class StrictRecord(BaseModel):
    """Base Pydantic model that forbids unexpected fields."""
    model_config = ConfigDict(extra="forbid")


class CategoryRecord(StrictRecord):
    """Schema for category records."""
    category_id: str
    title: str
    description: str = ""
    slug: str = ""
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    source_id: Optional[str] = None


class BranchRecord(StrictRecord):
    """Schema for branch records."""
    branch_id: str
    name: str
    description: str = ""
    source_id: Optional[str] = None


class CourseRecord(StrictRecord):
    """Schema for course records."""
    course_id: str
    title: str
    category_id: str
    branch_id: str
    summary: str
    content_hash: str
    source_id: Optional[str] = None


class SourceRecord(StrictRecord):
    """Schema for source/knowledge records."""
    source_id: str
    title: str
    category_id: str = ""
    branch_id: str = "general"
    summary: str = ""
    content_hash: str = ""


class CourseSectionRecord(StrictRecord):
    """Schema for course section records."""
    section_id: str
    course_id: str
    title: str
    body: str
    order: int
    source_id: Optional[str] = None


class ChangeProposalRecord(StrictRecord):
    """Schema for scraped content change proposals."""
    target_collection: Literal["categories", "branches", "courses", "coursesSections", "sources"]
    target_id: Optional[str] = None
    change_type: Literal["new", "updated", "duplicate", "conflict"]
    payload: Dict[str, Any]
    status: Literal["pending", "approved", "rejected", "deferred"] = "pending"
    detected_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class VersionRecord(StrictRecord):
    """Schema for version history snapshots of knowledge records."""
    collection_name: Literal["categories", "branches", "courses", "coursesSections", "sources"]
    document_id: str
    version_number: int
    snapshot: Dict[str, Any]
    approved_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


# Mapping of collection name to its validating Pydantic model.
RECORD_MODELS: Dict[str, Type[StrictRecord]] = {
    "categories": CategoryRecord,
    "branches": BranchRecord,
    "courses": CourseRecord,
    "sources": SourceRecord,
    "coursesSections": CourseSectionRecord,
}

# Default CSS selectors used when explicit selectors are not provided.
AUTO_SELECTORS = {
    "title": "h1, meta[property='og:title'], title",
    "name": "h1, meta[property='og:title'], title",
    "description": "meta[name='description'], meta[property='og:description']",
    "summary": "meta[name='description'], meta[property='og:description']",
    "body": "main, article, [role='main'], .prose, .content",
    "category_id": "[data-category-id], meta[name='tict:category_id']",
    "branch_id": "[data-branch-id], meta[name='tict:branch_id']",
    "course_id": "[data-course-id], meta[name='tict:course_id']",
    "section_id": "[data-section-id], meta[name='tict:section_id']",
    "slug": "[data-slug], meta[name='tict:slug']",
    "order": "[data-order], meta[name='tict:order']",
}


def normalize_text(value: Any) -> Optional[str]:
    """Collapse whitespace and return stripped text, or None when empty."""
    if value is None:
        return None
    return re.sub(r"\s+", " ", str(value)).strip() or None


def slugify(value: str) -> str:
    """Generate a URL/ID-safe slug from arbitrary text."""
    value = normalize_text(value) or ""
    value = re.sub(r"[^a-zA-Z0-9]+", "-", value.lower()).strip("-")
    return value or "untitled"


# URL path keywords used to infer related TICT identifiers.
COLLECTION_KEYWORDS = {
    "category_id": ("categories", "category", "categories/"),
    "branch_id": ("branches", "branch"),
    "course_id": ("courses", "course"),
}


def _best_category(text: str) -> str:
    return "undefined"



def detect_target_collection(html: str, url: str = "") -> str:
    """Guess which TICT collection a whole page/document belongs to.

    Pages are treated as complete documents (no automatic section splitting),
    so detection returns a document-level collection.
    """
    return "sources"


def derive_context(url: str, target_collection: str) -> Dict[str, str]:
    """Derive TICT identifiers from the URL structure so no manual ids are needed."""
    segments = [slugify(unquote(part)) for part in urlparse(url).path.split("/") if part]
    segments = [segment for segment in segments if segment != "untitled"]
    context: Dict[str, str] = {}
    for field, keywords in COLLECTION_KEYWORDS.items():
        for keyword in keywords:
            marker = keyword.rstrip("/")
            if marker in segments:
                index = segments.index(marker)
                if index + 1 < len(segments):
                    context[field] = segments[index + 1]
                    break
    if target_collection == "courses" and "course_id" not in context and segments:
        context["course_id"] = segments[-1]
    return context


# Ordered fallbacks for locating a page title.
TITLE_FALLBACKS = (
    "h1", "h2", "[itemprop='headline']", "meta[property='og:title']",
    "meta[name='twitter:title']", "meta[name='title']", "title",
)
# Ordered fallbacks for locating a description/summary.
DESCRIPTION_FALLBACKS = (
    "meta[name='description']", "meta[property='og:description']",
    "meta[name='twitter:description']", "p",
)
# Ordered fallbacks for locating main body content containers.
BODY_FALLBACKS = (
    "article", "main", "[role='main']", "#content", ".content",
    ".post", ".entry-content", ".prose", ".article-body",
)
# HTML tags excluded from visible text extraction.
SKIP_TEXT_TAGS = {"script", "style", "noscript", "template", "nav", "header", "footer", "aside", "form"}


def _title_from_url(url: str) -> Optional[str]:
    """Derive a human-readable title candidate from the URL path."""
    segments = [
        unquote(part) for part in urlparse(url).path.split("/") if part
    ]
    for segment in reversed(segments):
        text = normalize_text(segment.replace("-", " ").replace("_", " ").replace("+", " "))
        if text and not re.fullmatch(r"[\w.-]*\.[a-z]{2,}|\d+", text, flags=re.IGNORECASE):
            return text.capitalize()
    return None


def _is_generic_site_title(title: Optional[str]) -> bool:
    """Heuristic: titles that are likely site-wide banners rather than page titles."""
    if not title:
        return True
    lowered = title.casefold()
    generic_markers = (
        "join us", "black hat", "summit", "conference", "subscribe",
        "newsletter", "home", "welcome", "cookie",
    )
    return any(marker in lowered for marker in generic_markers)


def _title_matches_slug(title: Optional[str], url: str) -> bool:
    """Return True when the title shares meaningful tokens with the URL slug."""
    if not title or not url:
        return False
    slug = _title_from_url(url) or ""
    slug_tokens = {t for t in re.findall(r"[a-z0-9]+", slug.casefold()) if len(t) >= 3}
    title_tokens = {t for t in re.findall(r"[a-z0-9]+", title.casefold()) if len(t) >= 3}
    return bool(slug_tokens and title_tokens & slug_tokens)


def _universal_title(soup: BeautifulSoup, url: str) -> Optional[str]:
    slug_title = _title_from_url(url)

    # Jina AI markdown format: prefer a specific content heading over generic metadata.
    pre_tag = soup.select_one("pre")
    if pre_tag:
        text = pre_tag.get_text("\n", strip=False)
        meta_title = None
        heading_candidates: List[str] = []
        for raw in text.split("\n"):
            line = raw.strip()
            if meta_title is None and line.startswith("Title:"):
                meta_title = normalize_text(line[6:].strip())
            if re.match(r"^#{1,3}\s+", line):
                heading = normalize_text(re.sub(r"^#{1,3}\s+", "", line))
                if heading:
                    heading_candidates.append(heading)
        for heading in heading_candidates:
            if _title_matches_slug(heading, url) or (not _is_generic_site_title(heading) and _is_generic_site_title(meta_title)):
                return heading
        if meta_title and not _is_generic_site_title(meta_title):
            return meta_title
        if heading_candidates:
            return heading_candidates[0]
        if slug_title:
            return slug_title
        if meta_title:
            return meta_title

    # Prefer headings inside main content containers before site-wide headings/meta.
    for container_selector in ("main h1", "main h2", "article h1", "article h2", "[role='main'] h1", "[role='main'] h2"):
        node = soup.select_one(container_selector)
        if node is not None:
            text = normalize_text(node.get_text(" ", strip=True))
            if text and not _is_generic_site_title(text):
                return text

    for selector in TITLE_FALLBACKS:
        node = soup.select_one(selector)
        if node is None:
            continue
        text = normalize_text(node.get("content") or node.get_text(" ", strip=True))
        if text and (not _is_generic_site_title(text) or not slug_title):
            return text
    return slug_title or "Untitled page"


def _universal_description(soup: BeautifulSoup) -> str:
    """Extract a best-effort page description from common meta/content nodes."""
    for selector in DESCRIPTION_FALLBACKS:
        node = soup.select_one(selector)
        if node is None:
            continue
        text = normalize_text(node.get("content") or node.get_text(" ", strip=True))
        if text:
            return text
    return ""


def _visible_text(node) -> str:
    """Return normalized visible text from a node, excluding non-content tags."""
    clone = BeautifulSoup(str(node), "html.parser")
    for unwanted in clone(SKIP_TEXT_TAGS):
        unwanted.decompose()
    return normalize_text(clone.get_text(" ", strip=True)) or ""


def _strip_markdown(text: str) -> str:
    """Remove common Markdown/HTML syntax while preserving readable text."""
    if not text:
        return ""
    # code fences
    text = re.sub(r"```[\s\S]*?```", lambda m: re.sub(r"^```.*\n?|```$", "", m.group(0), flags=re.MULTILINE), text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    # images ![alt](url) -> alt
    text = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r"\1", text)
    # links [text](url) -> text
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    # headings
    text = re.sub(r"^\s{0,3}#{1,6}\s+", "", text, flags=re.MULTILINE)
    # blockquotes
    text = re.sub(r"^\s{0,3}>\s?", "", text, flags=re.MULTILINE)
    # emphasis/bold/strike
    text = re.sub(r"(\*\*|__)(.*?)\1", r"\2", text)
    text = re.sub(r"(\*|_)(.*?)\1", r"\2", text)
    text = re.sub(r"~~(.*?)~~", r"\1", text)
    # horizontal rules / list markers
    text = re.sub(r"^\s*([-*_])\s*\1\s*\1[\-\*_ ]*$", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*[-*+]\s+", "", text, flags=re.MULTILINE)
    text = re.sub(r"^\s*\d+\.\s+", "", text, flags=re.MULTILINE)
    # html leftovers
    text = re.sub(r"<[^>]+>", "", text)
    # collapse excessive blank lines but preserve paragraphs
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _visible_text_preserve_lines(node) -> str:
    """Extract visible text while preserving paragraph/line structure."""
    clone = BeautifulSoup(str(node), "html.parser")
    for unwanted in clone(SKIP_TEXT_TAGS):
        unwanted.decompose()
    for br in clone.find_all("br"):
        br.replace_with("\n")
    for block in clone.find_all(["p", "div", "section", "article", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr"]):
        if block.string is not None:
            block.string.replace_with(block.get_text(" ", strip=False) + "\n")
        else:
            block.append("\n")
    text = clone.get_text("\n", strip=False)
    text = re.sub(r"\r\n?", "\n", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n[ \t]+", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    # trim each line but keep paragraph breaks
    lines = [ln.strip() for ln in text.split("\n")]
    return "\n".join(lines).strip()


def _universal_body(soup: BeautifulSoup) -> str:
    """Grab the page's main content: known containers, else the text-heaviest node, else everything."""
    # Check for Jina AI markdown format first
    pre_tag = soup.select_one("pre")
    if pre_tag:
        text = pre_tag.get_text(" ", strip=True)
        # Remove the title/URL source lines from Jina output
        lines = text.split("\n")
        content_lines = []
        skip_next = False
        for line in lines:
            if skip_next:
                skip_next = False
                continue
            if line.startswith("Title:") or line.startswith("URL Source:") or line.startswith("Markdown Content:"):
                skip_next = True
                continue
            if line.strip():
                content_lines.append(line)
        if content_lines:
            return "\n".join(content_lines)
    
    for selector in BODY_FALLBACKS:
        node = soup.select_one(selector)
        if node is not None:
            text = _visible_text(node)
            if text:
                return text
    candidates = []
    for node in soup.find_all(["div", "section", "article", "td", "pre", "main"]):
        text = _visible_text(node)
        if len(text) > 80:
            candidates.append((len(text), text))
    if candidates:
        candidates.sort(reverse=True)
        best = candidates[0][1]
        # Prefer a nested container only when it clearly holds the bulk of the text.
        for length, text in candidates:
            if length >= len(best) * 0.5 and len(text) < len(best):
                best = text
                break
        return best
    return _visible_text(soup.body or soup)


def extract_full_page_text(html: str, url: str = "") -> str:
    """Return the complete readable page text without HTML or markdown formatting."""
    soup = BeautifulSoup(html, "html.parser")
    # Rendered/browser content: markdown inside <pre> (Jina-style only)
    pre_tag = soup.select_one("pre")
    if pre_tag:
        raw = pre_tag.get_text("\n", strip=False)
        # Only treat as Jina markdown if it contains Jina-specific markers
        if "Title:" in raw or "URL Source:" in raw or "Markdown Content:" in raw:
            lines = raw.split("\n")
            content_lines = []
            skip_meta_block = True
            for line in lines:
                stripped = line.strip()
                if skip_meta_block:
                    if stripped.startswith("Title:") or stripped.startswith("URL Source:") or stripped.startswith("Final URL:") or stripped.startswith("Markdown Content:"):
                        continue
                    if stripped == "":
                        # skip blank lines in metadata header
                        if not content_lines:
                            continue
                    skip_meta_block = False
                content_lines.append(line.rstrip())
            if content_lines:
                return _strip_markdown("\n".join(content_lines).strip())
    # Normal HTML: get full page text preserving line breaks
    root = soup.select_one("main, article, [role='main']") or soup.body or soup
    text = _visible_text_preserve_lines(root)
    if text:
        return text
    return _visible_text_preserve_lines(soup)


def _extract_sections_from_headings(soup: BeautifulSoup) -> List[Dict[str, Any]]:
    """Extract sections from headings (h1-h3) and their following content.
    
    Returns a list of sections with title, body, and order.
    This enables universal scraping of any website by converting
    heading structure into TICT course sections.
    """
    sections = []
    order = 0
    
    # Find all headings h1, h2, h3
    headings = soup.find_all(["h1", "h2", "h3"])
    
    for heading in headings:
        title = normalize_text(heading.get_text(" ", strip=True))
        if not title:
            continue
            
        # Collect content until next heading of same or higher level
        body_parts = []
        heading_level = int(heading.name[1])
        
        for sibling in heading.find_next_siblings():
            if sibling.name and sibling.name in ["h1", "h2", "h3"]:
                next_level = int(sibling.name[1])
                if next_level <= heading_level:
                    break
            if sibling.name and sibling.name not in SKIP_TEXT_TAGS:
                text = _visible_text(sibling)
                if text and len(text) > 10:
                    body_parts.append(text)
        
        body = "\n\n".join(body_parts) if body_parts else ""
        
        if body or title:
            order += 1
            sections.append({
                "title": title,
                "body": body,
                "order": order,
                "level": heading_level,
            })
    
    return sections


def _universal_extract_course_and_sections(soup: BeautifulSoup, url: str) -> Dict[str, Any]:
    """Universal extraction that creates a course with sections from any webpage.
    
    Extracts:
    - Main title (h1 or page title)
    - Full body content (all visible text)
    - Sections from heading structure (h2, h3 as subsections)
    """
    title = _universal_title(soup, url)
    full_body = _universal_body(soup)
    sections = _extract_sections_from_headings(soup)
    
    if not sections and full_body:
        sections = [{
            "title": title,
            "body": full_body,
            "order": 1,
            "level": 1,
        }]
    
    return {
        "title": title,
        "body": full_body,
        "sections": sections,
    }


def _read_selector(soup: BeautifulSoup, selector: Optional[str], field: str) -> Optional[str]:
    if not selector:
        return None
    try:
        node = soup.select_one(selector)
    except Exception as exc:
        raise ValueError(f"Invalid CSS selector for {field}: {selector}") from exc
    if node is None:
        return None
    data_attribute = {
        "category_id": "data-category-id",
        "branch_id": "data-branch-id",
        "course_id": "data-course-id",
        "section_id": "data-section-id",
        "slug": "data-slug",
        "order": "data-order",
    }.get(field)
    if data_attribute and node.get(data_attribute):
        return normalize_text(node.get(data_attribute))
    for attribute in ("content", "datetime", "value"):
        if node.get(attribute):
            return normalize_text(node.get(attribute))
    if field in {"url"} and node.get("href"):
        return normalize_text(node.get("href"))
    return normalize_text(node.get_text(" ", strip=True))


def _record_hash(payload: Dict[str, Any]) -> str:
    """Compute a stable SHA-256 hash for a record payload (excluding content_hash)."""
    canonical = {key: value for key, value in payload.items() if key != "content_hash"}
    encoded = json.dumps(canonical, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def validate_tict_record(target_collection: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    """Validate and normalize a payload against the target collection schema."""
    model = RECORD_MODELS.get(target_collection)
    if model is None:
        raise ValueError(f"Unsupported TICT collection: {target_collection}")
    try:
        validated = model.model_validate(payload).model_dump(mode="python")
        if target_collection == "courses":
            validated["content_hash"] = _record_hash(validated)
        return validated
    except ValidationError as exc:
        raise ValueError(f"Invalid {target_collection} record: {exc}") from exc


def extract_tict_payload(
    html: str,
    target_collection: str,
    selectors: Dict[str, str],
    context: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Extract, enrich, and validate a TICT record payload from page HTML.

    Uses universal extraction when selectors are absent and attaches complete
    readable full-page text as `_full_text` for review/UI. Scraping stores whole
    documents (no automatic section splitting into separate knowledge records).
    """
    if target_collection not in RECORD_MODELS:
        raise ValueError(f"Unsupported TICT collection: {target_collection}")
    soup = BeautifulSoup(html, "html.parser")
    context = dict(context or {})
    context.setdefault("url", "")
    
    is_universal = not selectors or not any(selectors.values())
    
    if target_collection == "courses" and is_universal:
        title = _universal_title(soup, context.get("url", ""))
        body = _universal_body(soup)

        course_id = context.get("course_id") or slugify(title)
        # Store full page content in summary for courses (whole document, no section splitting).
        full_summary = body if body else (_universal_description(soup) or "")
        payload = {
            "course_id": course_id,
            "title": title,
            "category_id": context.get("category_id") or "",
            "branch_id": context.get("branch_id") or "",
            "summary": full_summary,
        }
        if context.get("source_id"):
            payload["source_id"] = context.get("source_id")
        payload["content_hash"] = _record_hash(payload)
    elif target_collection == "sources" and is_universal:
        title = _universal_title(soup, context.get("url", ""))
        body = _universal_body(soup)
        source_id = context.get("source_id") or slugify(title)
        category_id = context.get("category_id") or _best_category(f"{title} {body}")
        payload = {
            "source_id": source_id,
            "title": title,
            "url": context.get("url", ""),
            "category_id": category_id,
            "branch_id": context.get("branch_id") or "general",
            "summary": body if body else (_universal_description(soup) or ""),
        }
        if context.get("source_id"):
            payload["source_id"] = context.get("source_id")
        payload["content_hash"] = _record_hash(payload)
        payload["_full_text"] = extract_full_page_text(html, context.get("url", ""))
        return payload

    elif target_collection == "coursesSections" and is_universal:
        course_id = context.get("course_id")
        if not course_id:
            raise ValueError("Could not determine the related course for this section from the page or URL; set the source's related course_id.")
        
        extracted = _universal_extract_course_and_sections(soup, context.get("url", ""))
        if extracted["sections"]:
            section = extracted["sections"][0]
            payload = {
                "section_id": slugify(section["title"]),
                "course_id": course_id,
                "title": section["title"],
                "body": section["body"],
                "order": section["order"],
            }
            if context.get("source_id"):
                payload["source_id"] = context.get("source_id")
        else:
            title = _universal_title(soup, context.get("url", ""))
            body = _universal_body(soup)
            payload = {
                "section_id": slugify(title),
                "course_id": course_id,
                "title": title,
                "body": body,
                "order": context.get("order", 1),
            }
            if context.get("source_id"):
                payload["source_id"] = context.get("source_id")
    else:
        fields = {
            "categories": ("title", "description", "category_id", "slug"),
            "branches": ("title", "name", "description", "branch_id"),
            "courses": ("title", "summary", "body", "course_id", "category_id", "branch_id"),
            "coursesSections": ("title", "body", "course_id", "section_id", "order"),
            "sources": ("title", "summary", "source_id", "category_id"),
        }[target_collection]
        values: Dict[str, Optional[str]] = {}
        for field in fields:
            selector = selectors.get(field) or AUTO_SELECTORS.get(field)
            value = _read_selector(soup, selector, field)
            if field in {"body", "summary", "description"} and not value and not selectors.get(field):
                value = _universal_body(soup) if field in {"body"} else _universal_description(soup)
            values[field] = value
        
        if target_collection == "categories":
            title = values.get("title") or _universal_title(soup, context.get("url", ""))
            payload = {
                "category_id": values.get("category_id") or context.get("category_id") or slugify(title),
                "title": title,
                "description": values.get("description") or _universal_description(soup),
                "slug": values.get("slug") or slugify(title),
                "created_at": datetime.now(timezone.utc),
            }
            if context.get("source_id"):
                payload["source_id"] = context.get("source_id")
        elif target_collection == "branches":
            name = values.get("name") or values.get("title") or _universal_title(soup, context.get("url", ""))
            payload = {
                "branch_id": values.get("branch_id") or context.get("branch_id") or slugify(name),
                "name": name,
                "description": values.get("description") or _universal_description(soup),
            }
            if context.get("source_id"):
                payload["source_id"] = context.get("source_id")
        elif target_collection == "courses":
            title = values.get("title") or _universal_title(soup, context.get("url", ""))
            body = values.get("body") or _universal_body(soup)
            payload = {
                "course_id": values.get("course_id") or context.get("course_id") or slugify(title),
                "title": title,
                "category_id": values.get("category_id") or context.get("category_id") or "",
                "branch_id": values.get("branch_id") or context.get("branch_id") or "",
                "summary": values.get("summary") or _universal_description(soup) or body,
            }
            if context.get("source_id"):
                payload["source_id"] = context.get("source_id")
            payload["content_hash"] = _record_hash(payload)
        else:
            title = values.get("title") or _universal_title(soup, context.get("url", ""))
            body = values.get("body") or values.get("content") or _universal_body(soup)
            course_id = values.get("course_id") or context.get("course_id")
            if not course_id:
                raise ValueError("Could not determine the related course for this section from the page or URL; set the source's related course_id.")
            try:
                order = int(values.get("order") or context.get("order") or 0)
            except ValueError as exc:
                raise ValueError("Course section order must be an integer.") from exc
            payload = {
                "section_id": values.get("section_id") or slugify(title),
                "course_id": course_id,
                "title": title,
                "body": body,
                "order": order,
            }
            if context.get("source_id"):
                payload["source_id"] = context.get("source_id")
    # Attach complete readable page text for review/UI (internal, stripped before approval storage).
    extracted_sections = payload.pop("_extracted_sections", None)
    full_text = extract_full_page_text(html, context.get("url", ""))
    validated = validate_tict_record(target_collection, payload)
    if extracted_sections is not None:
        validated["_extracted_sections"] = extracted_sections
    if full_text:
        validated["_full_text"] = full_text
    return validated


def content_hash_for_record(record: Dict[str, Any]) -> str:
    """Public helper to compute the canonical content hash for a record."""
    return _record_hash(record)