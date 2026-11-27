// Synthetic data for the page tests (WP-05). All names invented.

export function agent(id, over = {}) {
  return {
    id, parentId: 'main', kind: 'direct', name: 'Task ' + id, type: 'general-purpose',
    model: 'claude-sonnet-5-5', family: 'sonnet', status: 'done', phase: null, workflowId: null,
    startedAt: 1000, lastActivity: 1100, endedAt: 1100, tokens: { in: 1, out: 2, cacheRead: 3, cacheWrite: 4 },
    ...over,
  };
}

export function mainAgent(over = {}) {
  return agent('main', { parentId: null, kind: 'main', name: 'Main session', type: 'main', model: 'claude-opus-5-5', family: 'opus', status: 'working', endedAt: null, ...over });
}

// graph with `direct` direct agents and workflows given as [name, phases, perPhase]
export function graph(session = 's1', { direct = 3, workflows = [], extra = [] } = {}) {
  const agents = [mainAgent()];
  for (let i = 0; i < direct; i++) agents.push(agent('d' + i));
  const wfs = [];
  workflows.forEach(([name, phases, perPhase], wi) => {
    const id = 'wf_' + wi;
    const ids = [];
    phases.forEach((p) => {
      for (let j = 0; j < perPhase; j++) {
        const aid = id + '-' + p + '-' + j;
        ids.push(aid);
        agents.push(agent(aid, { kind: 'workflow', workflowId: id, phase: p, name: p.toLowerCase() + '-' + j }));
      }
    });
    wfs.push({ id, name, phases, agentIds: ids, done: ids.length, total: ids.length });
  });
  agents.push(...extra);
  return { session, live: true, agents, workflows: wfs, edges: agents.filter((a) => a.parentId).map((a) => ({ from: a.parentId, to: a.id, kind: 'started', count: 1, summary: '' })) };
}

export function session(id, over = {}) {
  return {
    id, pid: 100, project: 'proj-' + id, entrypoint: 'vscode', state: 'working', live: true,
    startedAt: 1000, idleSince: 2000, rssKB: 10240, agentCount: 0, backgroundTasks: [], ...over,
  };
}
