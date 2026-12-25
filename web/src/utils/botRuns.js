/** 运行页只在可由后端重跑的终态展示重跑入口。 */
export const canRerunBotRun = (run) =>
  Boolean(run) &&
  ['completed', 'failed', 'cancelled'].includes(run.status) &&
  !(run.kind === 'look_around' && run.status === 'completed')
