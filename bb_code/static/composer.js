(() => {
  const box = $('prompt');
  let stack = [], cursor = 0, draft = '', generation = 0, prior = false;
  function reset() { cursor = stack.length; draft = ''; }
  box.addEventListener('input', reset);
  box.title = 'Return to send · Shift+Return for a new line · ↑ ↓ recall prompts';
  window.composerHistory = {
    hasMessages: () => prior || stack.length > 0,
    async load(root, thread, entries) {
      const current = ++generation;
      stack = []; prior = entries.length > 0; reset();
      try {
        const response = await api('/api/chat/history', {
          method:'POST', headers:{'Content-Type':'application/json'},
          body:JSON.stringify({root,thread})
        });
        if (current !== generation || state.root !== root) return;
        const stored = response.messages.map(([message]) => message);
        const older = state.agentRuns.filter(r => r.details?.repository === root &&
          (r.details.thread_id || '') === thread).sort((a,b)=>String(a.started_at).localeCompare(String(b.started_at)))
          .map(r=>r.details.task).filter(t=>t && !stored.includes(t));
        stack = [...older,...stored].slice(-200);
        reset();
        if (!thread) for (const [message,reply] of response.messages) {
          if (reply) { addMessage('user',message); addMessage('assistant',reply); }
        }
        updateAgentComposer();
      } catch(e) { setStatus('History unavailable · '+e); }
    },
    sent(message) {
      generation++;
      stack.push(message);
      if (stack.length > 200) stack.shift();
      reset();
    },
    recall(event) {
      if (!stack.length || event.altKey || event.metaKey || event.ctrlKey || event.shiftKey ||
          box.selectionStart !== box.selectionEnd) return;
      const up = event.key === 'ArrowUp', down = event.key === 'ArrowDown';
      if (!up && !down) return;
      if (up && (cursor === 0 || box.value.slice(0,box.selectionStart).includes('\n'))) return;
      if (down && (cursor === stack.length || box.value.slice(box.selectionEnd).includes('\n'))) return;
      event.preventDefault();
      if (cursor === stack.length) draft = box.value;
      cursor += up ? -1 : 1;
      box.value = cursor === stack.length ? draft : stack[cursor];
      box.setSelectionRange(box.value.length,box.value.length);
    }
  };
})();
