-- Match the Prisma JSON path and cursor order while excluding unassigned tasks.
CREATE INDEX "tasks_delegated_page_idx" ON "tasks" (
  "tenantId", ("delegation" #> ARRAY['assigneeUserId']::text[]), "updatedAt" DESC, "id" DESC
) WHERE "deletedAt" IS NULL AND ("delegation" #> ARRAY['assigneeUserId']::text[]) IS NOT NULL;
