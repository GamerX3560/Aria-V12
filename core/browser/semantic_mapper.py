"""
ARIA v8.2 — Semantic DOM Mapper

Converts raw HTML DOM elements into stable, human-readable semantic concepts
that LLMs can reason about reliably. This is the core enabler for zero-shot
browser navigation — ARIA can interact with ANY website without per-site training.

Inspired by: amazon-science/AgentOccam (DOM-to-Action Translation Layer)
Source: NEXUS Research Run 20260416_224902

The key insight from AgentOccam: LLMs fail on raw DOM because selectors like
`div#login-btn.MuiButton-root` are fragile and meaningless. Instead, we
translate DOM elements into semantic concepts like:
    "Login Button" → click
    "Email Input (required)" → type
    "Navigation Menu → Settings" → click

This makes ARIA's browser actions robust against:
  - CSS class renaming (React/Tailwind regeneration)
  - DOM restructuring (same UI, different nesting)
  - Framework differences (same form on React vs Vue vs vanilla)
"""

import logging
from typing import List, Dict, Any, Optional
from dataclasses import dataclass, field

log = logging.getLogger("ARIA.semantic_dom")

# ARIA roles that carry strong semantic meaning
SEMANTIC_ROLES = {
    "button",
    "link",
    "textbox",
    "checkbox",
    "radio",
    "combobox",
    "menuitem",
    "tab",
    "switch",
    "slider",
    "search",
    "navigation",
    "dialog",
    "alertdialog",
    "menu",
    "toolbar",
    "progressbar",
    "listbox",
    "option",
    "heading",
    "img",
    "banner",
    "main",
    "complementary",
    "contentinfo",
    "form",
    "region",
}

# Tags that map to implicit roles
TAG_TO_ROLE = {
    "a": "link",
    "button": "button",
    "input": "input",
    "select": "combobox",
    "textarea": "textbox",
    "nav": "navigation",
    "form": "form",
    "dialog": "dialog",
    "header": "banner",
    "main": "main",
    "footer": "contentinfo",
    "aside": "complementary",
    "h1": "heading",
    "h2": "heading",
    "h3": "heading",
    "h4": "heading",
    "h5": "heading",
    "h6": "heading",
    "img": "image",
    "video": "media",
    "audio": "media",
    "table": "table",
    "ul": "list",
    "ol": "list",
}

# Input types that need special labels
INPUT_TYPE_LABELS = {
    "text": "Text Input",
    "email": "Email Input",
    "password": "Password Input",
    "number": "Number Input",
    "tel": "Phone Input",
    "url": "URL Input",
    "search": "Search Input",
    "date": "Date Input",
    "file": "File Upload",
    "checkbox": "Checkbox",
    "radio": "Radio Button",
    "submit": "Submit Button",
    "reset": "Reset Button",
    "hidden": "hidden",
}


@dataclass
class SemanticElement:
    """A DOM element translated into a stable semantic concept."""

    # Identity
    concept: str  # e.g., "Login Button", "Email Input (required)"
    role: str  # e.g., "button", "link", "textbox"
    action: str  # e.g., "click", "type", "select", "scroll"

    # Locator chain (most stable → least stable)
    locators: List[str] = field(
        default_factory=list
    )  # ["role=button[name='Login']", "text=Login", "#login-btn"]

    # Context
    text: str = ""  # Visible text content
    value: str = ""  # Current value (for inputs)
    placeholder: str = ""  # Placeholder text
    required: bool = False
    disabled: bool = False
    visible: bool = True

    # Hierarchy
    parent_concept: str = ""  # e.g., "Navigation Menu", "Login Form"
    depth: int = 0

    # Metadata
    tag: str = ""
    attrs: Dict[str, str] = field(default_factory=dict)

    @property
    def interactive(self) -> bool:
        return (
            self.action in ("click", "type", "select", "toggle", "upload")
            and not self.disabled
        )

    def __str__(self) -> str:
        parts = [self.concept]
        if self.required:
            parts.append("(required)")
        if self.disabled:
            parts.append("(disabled)")
        if self.value:
            parts.append(f'= "{self.value[:30]}"')
        if self.parent_concept:
            return f"{self.parent_concept} → {' '.join(parts)}"
        return " ".join(parts)


class SemanticDOMMapper:
    """
    Translates a raw Playwright page DOM into stable semantic concepts.

    Usage:
        mapper = SemanticDOMMapper()
        elements = await mapper.map_page(page)

        # Get the semantic view for the LLM
        semantic_view = mapper.format_for_llm(elements)

        # Find a specific element
        login_btn = mapper.find(elements, "Login Button")
        await page.click(login_btn.locators[0])
    """

    async def map_page(self, page, max_elements: int = 100) -> List[SemanticElement]:
        """
        Extract all interactive + landmark elements from a Playwright page
        and translate them into semantic concepts.
        """
        # Use Playwright's accessibility tree as the primary source
        # This is MORE stable than CSS selectors because it reflects
        # the actual semantic structure the browser computed
        try:
            ax_tree = await page.accessibility.snapshot(interesting_only=True)
            if ax_tree:
                elements = self._parse_ax_tree(ax_tree, max_elements=max_elements)
                if elements:
                    return elements
        except Exception as e:
            log.debug(f"Accessibility tree fallback: {e}")

        # Fallback: parse the DOM directly
        return await self._parse_dom_directly(page, max_elements)

    def _parse_ax_tree(
        self,
        node: dict,
        parent_concept: str = "",
        depth: int = 0,
        results: list = None,
        max_elements: int = 100,
    ) -> List[SemanticElement]:
        """Recursively parse the accessibility snapshot tree."""
        if results is None:
            results = []
        if len(results) >= max_elements:
            return results

        role = node.get("role", "")
        name = node.get("name", "")
        value = node.get("value", "")

        # Determine if this node is semantically interesting
        is_interactive = role in {
            "button",
            "link",
            "textbox",
            "checkbox",
            "radio",
            "combobox",
            "menuitem",
            "tab",
            "switch",
            "slider",
            "searchbox",
            "option",
        }
        is_landmark = role in {
            "heading",
            "navigation",
            "banner",
            "main",
            "form",
            "dialog",
            "alertdialog",
            "complementary",
            "region",
        }

        current_concept = parent_concept

        if is_interactive or is_landmark:
            concept = self._build_concept(role, name, value)
            action = self._role_to_action(role)

            # Build robust locator chain
            locators = []
            if name:
                locators.append(f"role={role}[name='{self._escape_locator(name)}']")
                locators.append(f"text={name}")
            if role:
                locators.append(f"role={role}")

            elem = SemanticElement(
                concept=concept,
                role=role,
                action=action,
                locators=locators,
                text=name,
                value=str(value) if value else "",
                required=node.get("required", False),
                disabled=node.get("disabled", False),
                parent_concept=parent_concept,
                depth=depth,
            )
            results.append(elem)

            if is_landmark:
                current_concept = concept

        # Recurse into children
        for child in node.get("children", []):
            self._parse_ax_tree(
                child, current_concept, depth + 1, results, max_elements
            )

        return results

    async def _parse_dom_directly(
        self, page, max_elements: int = 100
    ) -> List[SemanticElement]:
        """Fallback DOM parser using Playwright element queries."""
        elements = []

        # Query all interactive elements
        selectors = [
            ("a[href]", "link"),
            ("button", "button"),
            ("input:not([type='hidden'])", "input"),
            ("select", "combobox"),
            ("textarea", "textbox"),
            ("[role]", "custom"),
        ]

        for sel, default_role in selectors:
            if len(elements) >= max_elements:
                break
            try:
                handles = await page.query_selector_all(sel)
                for handle in handles[:20]:  # Cap per selector
                    if len(elements) >= max_elements:
                        break
                    elem = await self._handle_to_semantic(handle, default_role)
                    if elem and elem.concept != "hidden":
                        elements.append(elem)
            except Exception:
                continue

        return elements

    async def _handle_to_semantic(
        self, handle, default_role: str
    ) -> Optional[SemanticElement]:
        """Convert a Playwright ElementHandle to a SemanticElement."""
        try:
            info = await handle.evaluate("""el => ({
                tag: el.tagName.toLowerCase(),
                role: el.getAttribute('role') || '',
                text: (el.innerText || el.textContent || '').trim().substring(0, 80),
                value: el.value || '',
                type: el.getAttribute('type') || '',
                name: el.getAttribute('name') || '',
                id: el.id || '',
                placeholder: el.getAttribute('placeholder') || '',
                ariaLabel: el.getAttribute('aria-label') || '',
                required: el.required || false,
                disabled: el.disabled || false,
                href: el.getAttribute('href') || '',
                className: el.className || '',
            })""")

            if not info:
                return None

            tag = info["tag"]
            role = info["role"] or TAG_TO_ROLE.get(tag, default_role)

            # Build the human-readable concept name
            label = (
                info["ariaLabel"]
                or info["text"]
                or info["placeholder"]
                or info["name"]
                or info["id"]
            )

            if tag == "input":
                input_type = info.get("type", "text") or "text"
                if input_type == "hidden":
                    return None
                type_label = INPUT_TYPE_LABELS.get(
                    input_type, f"{input_type.title()} Input"
                )
                concept = f"{label} {type_label}" if label else type_label
            elif tag == "a":
                concept = f"{label} Link" if label else "Link"
            elif tag == "button" or role == "button":
                concept = f"{label} Button" if label else "Button"
            else:
                concept = label or f"{tag} element"

            # Build locator chain (most stable first)
            locators = []
            if info["ariaLabel"]:
                locators.append(
                    f"[aria-label='{self._escape_locator(info['ariaLabel'])}']"
                )
            if info["id"]:
                locators.append(f"#{info['id']}")
            if info["text"] and len(info["text"]) < 50:
                locators.append(f"text={info['text']}")
            if info["name"]:
                locators.append(f"[name='{info['name']}']")

            action = self._role_to_action(role)

            return SemanticElement(
                concept=concept.strip(),
                role=role,
                action=action,
                locators=locators,
                text=info["text"],
                value=info["value"],
                placeholder=info["placeholder"],
                required=info["required"],
                disabled=info["disabled"],
                tag=tag,
            )
        except Exception:
            return None

    def format_for_llm(
        self, elements: List[SemanticElement], interactive_only: bool = True
    ) -> str:
        """
        Format the semantic elements into a compact string
        that the LLM can reason about effectively.
        """
        lines = ["## Page Elements\n"]

        current_section = ""
        for i, el in enumerate(elements):
            if interactive_only and not el.interactive and el.role != "heading":
                continue

            # Section headers for landmarks
            if el.parent_concept and el.parent_concept != current_section:
                current_section = el.parent_concept
                lines.append(f"\n### {current_section}")

            # Format: [idx] Concept (action) = "value"
            parts = [f"[{i}] {el.concept}"]
            if el.action and el.interactive:
                parts.append(f"→ {el.action}")
            if el.value:
                parts.append(f'= "{el.value[:40]}"')
            if el.required:
                parts.append("*required")
            if el.disabled:
                parts.append("(disabled)")

            lines.append("  ".join(parts))

        return "\n".join(lines)

    def find(
        self, elements: List[SemanticElement], concept_query: str
    ) -> Optional[SemanticElement]:
        """Find an element by fuzzy concept matching."""
        query = concept_query.lower()

        # Exact match first
        for el in elements:
            if el.concept.lower() == query:
                return el

        # Substring match
        for el in elements:
            if query in el.concept.lower():
                return el

        # Word overlap match
        query_words = set(query.split())
        best_match = None
        best_score = 0
        for el in elements:
            concept_words = set(el.concept.lower().split())
            overlap = len(query_words & concept_words)
            if overlap > best_score:
                best_score = overlap
                best_match = el

        return best_match if best_score > 0 else None

    @staticmethod
    def _build_concept(role: str, name: str, value: Any) -> str:
        """Build a human-readable concept from role + name."""
        role_label = {
            "button": "Button",
            "link": "Link",
            "textbox": "Text Input",
            "checkbox": "Checkbox",
            "radio": "Radio",
            "combobox": "Dropdown",
            "menuitem": "Menu Item",
            "tab": "Tab",
            "switch": "Toggle",
            "slider": "Slider",
            "searchbox": "Search Input",
            "option": "Option",
            "heading": "Heading",
            "navigation": "Navigation",
            "banner": "Header",
            "main": "Main Content",
            "form": "Form",
            "dialog": "Dialog",
            "complementary": "Sidebar",
            "region": "Section",
        }.get(role, role.title() if role else "Element")

        if name:
            return f"{name} {role_label}"
        return role_label

    @staticmethod
    def _role_to_action(role: str) -> str:
        """Map an ARIA role to its primary interaction action."""
        return {
            "button": "click",
            "link": "click",
            "menuitem": "click",
            "tab": "click",
            "option": "click",
            "textbox": "type",
            "searchbox": "type",
            "combobox": "type",
            "checkbox": "toggle",
            "radio": "toggle",
            "switch": "toggle",
            "slider": "slide",
            "heading": "read",
            "navigation": "navigate",
            "main": "read",
            "form": "fill",
            "dialog": "interact",
        }.get(role, "inspect")

    @staticmethod
    def _escape_locator(text: str) -> str:
        """Escape special characters for Playwright locators."""
        return text.replace("'", "\\'").replace('"', '\\"')
