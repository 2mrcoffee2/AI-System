# События задач

События хранятся в таблице events базы Store. Каждая запись содержит sequence, task_id, timestamp (UTC ISO 8601), component и payload (JSON).

Компоненты:

- state: новый status.
- action: action_id и status действия.
- checkpoint: завершённый step; история хранится в таблице checkpoints в той же транзакции.
- recovery: прерванное действие требует сверки.
- model_metrics: stage, role, model, duration_s, prompt_tokens, completion_tokens, load_s, prompt_eval_s, eval_s.
- error: type и message ошибки оркестратора.

Номера step начинаются с 0 и продолжаются после resume. События выдаются по sequence в порядке записи.
