(() => {
  const path = location.pathname;
  const workspace = () => path === '/my-plots' ? 'community'
    : path === '/staff-services' ? 'services'
    : path === '/cadastral-evidence' ? 'evidence'
    : path === '/fra' && location.hash === '#assets' ? 'monitoring' : 'registry';
  const prompts = {
    community: ['How do I submit a plot?', 'How many plots have I saved?'],
    services: ['How many submissions await review?', 'What should I prioritize?'],
    evidence: ['How do I review cadastral evidence?', 'Where can I see the parcel registry?'],
    monitoring: ['How many sensor metrics are flagged?', 'What should I prioritize?'],
    registry: ['How many claims await review?', 'What should I prioritize?'],
  };

  const panel = document.createElement('dialog');
  panel.className = 'assistant-panel';
  panel.setAttribute('aria-labelledby', 'assistantTitle');
  panel.innerHTML = `
    <header class="assistant-header">
      <div><h2 id="assistantTitle">Ask AranyaSetu</h2><p data-mode-status>Checking assistant mode</p></div>
      <button type="button" data-close aria-label="Close assistant">&times;</button>
    </header>
    <section class="assistant-thread" aria-label="Chat">
      <div class="assistant-welcome">
        <h3>What would you like to explore?</h3>
        <p>Ask about this workspace, its current data, or what to do next.</p>
        <div class="assistant-suggestions" aria-label="Suggested questions"></div>
      </div>
      <div class="assistant-log" role="log" aria-label="Conversation"></div>
    </section>
    <footer class="assistant-controls">
      <p class="assistant-status" role="status"></p>
      <form class="assistant-form">
        <label for="assistantQuestion">Your question</label>
        <textarea id="assistantQuestion" rows="2" maxlength="1500" placeholder="Ask a question about this workspace" required></textarea>
        <button type="submit">Send</button>
        <button type="button" data-stop hidden>Stop</button>
      </form>
      <div class="assistant-actions"><button type="button" data-clear disabled>New chat</button></div>
    </footer>`;
  const launcher = document.createElement('button');
  launcher.type = 'button';
  launcher.className = 'assistant-launch';
  launcher.textContent = 'Ask AranyaSetu';
  launcher.setAttribute('aria-haspopup', 'dialog');
  document.body.append(launcher, panel);

  const thread = panel.querySelector('.assistant-thread');
  const welcome = panel.querySelector('.assistant-welcome');
  const suggestions = panel.querySelector('.assistant-suggestions');
  const log = panel.querySelector('.assistant-log');
  const status = panel.querySelector('.assistant-status');
  const modeStatus = panel.querySelector('[data-mode-status]');
  const form = panel.querySelector('form');
  const input = form.querySelector('textarea');
  const send = form.querySelector('[type="submit"]');
  const stop = panel.querySelector('[data-stop]');
  const clear = panel.querySelector('[data-clear]');
  const messages = [];
  let pending;

  function showSuggestions() {
    suggestions.replaceChildren(...prompts[workspace()].map((question) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.textContent = question;
      button.addEventListener('click', () => {
        input.value = question;
        input.focus();
        form.requestSubmit();
      });
      return button;
    }));
  }

  launcher.addEventListener('click', async () => {
    showSuggestions();
    panel.showModal();
    thread.scrollTop = thread.scrollHeight;
    try {
      const response = await fetch('/api/assistant/status');
      if (!response.ok) throw new Error();
      const { mode } = await response.json();
      modeStatus.textContent = mode === 'model' ? 'AI model configured' : 'Live data mode';
    } catch {
      modeStatus.textContent = 'Assistant mode unavailable';
    }
  });
  panel.querySelector('[data-close]').addEventListener('click', () => panel.close());
  clear.addEventListener('click', () => {
    messages.length = 0;
    log.replaceChildren();
    clear.disabled = true;
    welcome.hidden = false;
    status.textContent = '';
    showSuggestions();
    input.focus();
  });
  stop.addEventListener('click', () => {
    pending?.abort();
    input.focus();
  });

  input.addEventListener('keydown', (event) => {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      if (!pending) form.requestSubmit();
    }
  });

  function appendMessage(text, role) {
    const node = document.createElement('div');
    node.className = 'assistant-message assistant-message--' + role;
    node.textContent = text;
    log.append(node);
    return node;
  }

  // Format common reply structures with DOM text nodes. Model text is never HTML.
  function formatReply(container, reply) {
    const nodes = [];
    function appendInline(node, text) {
      const labelOnly = text.replace(/\[([^\]\n]+)\]\([^)\n]+\)/g, '$1');
      labelOnly.split(/(\*\*[^*]+\*\*|\*[^*]+\*)/g).forEach((part, index) => {
        if (index % 2 === 0) node.append(part);
        else {
          const bold = part.startsWith('**');
          const mark = document.createElement(bold ? 'strong' : 'em');
          const edge = bold ? 2 : 1;
          mark.textContent = part.slice(edge, -edge);
          node.append(mark);
        }
      });
    }
    let activeList;
    for (const line of reply.split('\n')) {
      const item = line.match(/^\s*([-*]|\d+[.)])\s+(.+)$/);
      if (item) {
        const tag = /^\d/.test(item[1]) ? 'OL' : 'UL';
        if (activeList?.tagName !== tag) {
          activeList = document.createElement(tag);
          nodes.push(activeList);
        }
        const bullet = document.createElement('li');
        appendInline(bullet, item[2]);
        activeList.append(bullet);
        continue;
      }
      activeList = null;
      if (!line.trim()) continue;
      const heading = line.match(/^#{1,6}\s+(.+)$/);
      const block = document.createElement(heading ? 'h4' : 'p');
      appendInline(block, heading ? heading[1] : line.trim());
      nodes.push(block);
    }
    container.replaceChildren(...nodes);
  }

  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const question = input.value.trim();
    if (pending || !question) return;
    pending = new AbortController();
    send.hidden = true;
    stop.hidden = false;
    clear.disabled = true;
    welcome.hidden = true;
    input.value = '';
    const prompt = appendMessage(question, 'user');
    const reply = appendMessage('', 'assistant');
    const text = document.createElement('div');
    text.className = 'assistant-reply';
    reply.append(text);
    const metadata = document.createElement('div');
    metadata.className = 'assistant-meta';
    const attribution = document.createElement('p');
    const links = document.createElement('div');
    metadata.append(attribution, links);
    log.setAttribute('aria-busy', 'true');
    status.textContent = 'Preparing a reply';
    thread.scrollTop = thread.scrollHeight;
    let finished = false;

    function render(line) {
      if (!line) return;
      const item = JSON.parse(line);
      if (item.type === 'sources') {
        attribution.textContent = (item.mode === 'model' ? 'AI-generated' : 'Live data')
          + ' \u00b7 ' + new Date(item.retrieved_at).toLocaleString();
        for (const source of item.sources) {
          const link = document.createElement('a');
          link.href = source.url;
          link.textContent = source.label;
          links.append(link);
        }
      }
      if (item.type === 'fallback') {
        attribution.textContent = 'Live data \u00b7 ' + item.message;
        text.textContent = '';
      }
      if (item.type === 'text') {
        const follow = thread.scrollHeight - thread.scrollTop - thread.clientHeight < 64;
        text.textContent += item.text;
        status.textContent = 'Writing reply';
        if (follow) thread.scrollTop = thread.scrollHeight;
      }
      if (item.type === 'done') finished = true;
    }

    try {
      const response = await fetch('/api/assistant/chat', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ workspace: workspace(), messages: [...messages.slice(-8), { role: 'user', content: question }] }),
        signal: pending.signal,
      });
      if (response.status === 401) throw new Error('Your session expired. Sign in again to continue.');
      if (response.status === 429) throw new Error('Too many requests. Wait a moment and try again.');
      if (!response.ok || !response.body) throw new Error('Could not load workspace data. Try again.');
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';
      for (;;) {
        const { value, done } = await reader.read();
        buffer += decoder.decode(value, { stream: !done });
        const lines = buffer.split('\n');
        buffer = lines.pop();
        lines.forEach(render);
        if (done) break;
      }
      render(buffer);
      if (!finished) throw new Error('The reply was interrupted. Please try again.');
      const answer = text.textContent;
      const follow = thread.scrollHeight - thread.scrollTop - thread.clientHeight < 64;
      formatReply(text, answer);
      reply.append(metadata);
      if (follow) thread.scrollTop = thread.scrollHeight;
      messages.push({ role: 'user', content: question }, { role: 'assistant', content: answer.slice(0, 2500) });
      if (messages.length > 8) messages.splice(0, messages.length - 8);
      status.textContent = 'Reply ready.';
    } catch (error) {
      prompt.remove();
      reply.remove();
      welcome.hidden = messages.length > 0;
      if (!input.value.trim()) input.value = question;
      status.textContent = error.name === 'AbortError' ? 'Reply stopped.'
        : error instanceof TypeError ? 'Connection lost. Please try again.' : error.message;
    } finally {
      log.removeAttribute('aria-busy');
      pending = null;
      stop.hidden = true;
      send.hidden = false;
      clear.disabled = messages.length === 0;
    }
  });
})();
