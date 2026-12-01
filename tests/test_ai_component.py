"""A page that talks about chatbots does not run one."""

from __future__ import annotations

import pytest

from scanprivacy.observe.browser import ai_markers_of

# Found on a real FAQ page: the words, in prose and in a command, with no component at all.
PROSE = [
    "<p>MCP e lo standard aperto, nato in casa Anthropic, che trasforma un chatbot in un agente.</p>",
    "<pre>Chiamata API locale (OpenAI compatible): curl http://localhost:11434/v1/chat</pre>",
    '<a href="https://openai.com/research">OpenAI</a> <a href="/chatbot-in-azienda">chatbot</a>',
    '<h2 id="chatbot-in-azienda">Il chatbot in azienda</h2>',
    '<body class="post tag-openai category-chatbot"><article>...</article></body>',
    '<img src="/img/openai-logo.png" alt="chatbot"><meta name="description" content="chatbot guide">',
    '<script type="application/ld+json">{"keywords": "chatbot, openai"}</script>',
    '<!-- <script src="https://x.example/chatbot.js"></script> -->',
]

COMPONENTS = [
    '<script src="https://cdn.example.com/chatbot/widget.js"></script>',
    '<iframe src="https://console.dialogflow.com/api-client/demo/embedded/x"></iframe>',
    '<iframe src="https://chat.openai.com/embed"></iframe>',
    '<df-messenger agent-id="x"></df-messenger><openai-chatkit></openai-chatkit>',
    '<div id="chatbot-container"></div>',
    '<button class="btn ai-assistant-launcher">?</button>',
    '<div data-chatbot-id="42"></div>',
]


@pytest.mark.parametrize("html", PROSE)
def test_prose_about_ai_is_not_a_component(html):
    assert "ai-chat-widget" not in ai_markers_of(html)


@pytest.mark.parametrize("html", COMPONENTS)
def test_something_the_page_loads_or_builds_is(html):
    assert "ai-chat-widget" in ai_markers_of(html)


def test_the_disclosure_markers_still_come_from_the_whole_page():
    assert "ai-generated-badge" in ai_markers_of("<footer>Contenuto generato con IA</footer>")
    assert "ai-meta-disclosure" in ai_markers_of('<meta name="ai-generated" content="yes">')
    assert ai_markers_of("<p>niente</p>") == []
