-- 12-rag-hybrid.sql —— NFR-V-02/05/07 检索能力批（2026-08-24，nfr-graph-vector-rag.md）
-- NFR-V-02 混合检索（BM25+向量）/ NFR-V-05 chunk 元数据 / NFR-V-07 ACL 预留
-- kb_embedding 补 chunk_text_ts（tsvector 全文检索，词法路）+ GIN 索引；
-- 发布向量化时同步写入（knowledge._vectorize），既有行由本迁移回填（simple 分词免插件，
-- 演示基线确定性；生产可换 zhparser 需重建索引）。
ALTER TABLE kb_embedding ADD COLUMN IF NOT EXISTS chunk_text_ts tsvector;
-- 回填既有行（幂等：已填 tsvector 的行 to_tsvector 再计算等价，无副作用）
UPDATE kb_embedding SET chunk_text_ts = to_tsvector('simple', text)
 WHERE chunk_text_ts IS NULL;
CREATE INDEX IF NOT EXISTS idx_kb_chunk_ts ON kb_embedding
  USING GIN (chunk_text_ts);
-- 触发器：新插入/更新的 chunk 自动维护 tsvector（_vectorize 写入 text 后无需手动补）
CREATE OR REPLACE FUNCTION tg_kb_chunk_ts_sync() RETURNS trigger AS $$
BEGIN
  NEW.chunk_text_ts := to_tsvector('simple', NEW.text);
  RETURN NEW;
END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS trg_kb_chunk_ts_sync ON kb_embedding;
CREATE TRIGGER trg_kb_chunk_ts_sync
  BEFORE INSERT OR UPDATE OF text ON kb_embedding
  FOR EACH ROW EXECUTE FUNCTION tg_kb_chunk_ts_sync();

-- NFR-V-05：chunk 级元数据（来源分类/标题冗余——过滤检索 + 引用溯源展示）
ALTER TABLE kb_embedding ADD COLUMN IF NOT EXISTS src_category varchar(12);
ALTER TABLE kb_embedding ADD COLUMN IF NOT EXISTS src_title    varchar(200);

-- NFR-V-07：ACL 预留（多租户合规；缺省 NULL=全员可见，SC-05 语义不变）
ALTER TABLE kb_document ADD COLUMN IF NOT EXISTS acl_roles varchar(32)[];
