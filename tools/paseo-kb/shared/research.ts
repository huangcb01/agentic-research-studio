import { defineRpc } from "@getpaseo/plugin";
import { z } from "zod";

export const researchProjectItemSchema = z.object({
  name: z.string(),
  title: z.string(),
  path: z.string(),
  kb_mcp_ready: z.boolean(),
  superaris_bound: z.boolean(),
  has_research_wiki: z.boolean(),
  has_git: z.boolean().default(false),
  active_tasks: z.number().default(0),
  attention_count: z.number().default(0),
  recent_reports: z.number().default(0),
  runs_count: z.number().default(0),
  memory_files: z.number().default(0),
  board_error: z.string().nullable().optional(),
});

export type ResearchProjectItem = z.infer<typeof researchProjectItemSchema>;

export const researchDocSchema = z.object({
  relpath: z.string(),
  repo_relpath: z.string().nullable().optional(),
  path: z.string(),
  category: z.string(),
  modified_at: z.string(),
  size: z.number(),
});

export type ResearchDoc = z.infer<typeof researchDocSchema>;

export const kbResearchList = defineRpc({
  name: "kb.research.list",
  input: z.object({ repo: z.string() }),
  output: z.object({
    repo_root: z.string(),
    aris_repo: z.string(),
    projects: z.array(researchProjectItemSchema),
  }),
});

export const kbResearchInit = defineRpc({
  name: "kb.research.init",
  input: z.object({
    repo: z.string(),
    slug: z.string().min(1),
    title: z.string().optional(),
    gitInit: z.boolean().optional(),
    fromNote: z.string().optional(),
  }),
  output: z.object({
    project: z.string(),
    name: z.string(),
    title: z.string(),
    aris_repo: z.string(),
    writable: z.boolean(),
    has_git: z.boolean(),
    git_initialized: z.boolean(),
    seed_note_id: z.string().nullable().optional(),
    seed_note_title: z.string().nullable().optional(),
    research_brief: z.string().nullable().optional(),
    research_brief_status: z.string().nullable().optional(),
  }),
});

export const researchNoteOptionSchema = z.object({
  id: z.string(),
  title: z.string(),
  type: z.string(),
  status: z.string(),
  updated_at: z.string(),
  md_path: z.string(),
  source_count: z.number(),
});

export type ResearchNoteOption = z.infer<typeof researchNoteOptionSchema>;

export const kbResearchNotes = defineRpc({
  name: "kb.research.notes",
  input: z.object({
    repo: z.string(),
    query: z.string().optional(),
    limit: z.number().int().positive().max(200).optional(),
  }),
  output: z.object({
    notes: z.array(researchNoteOptionSchema),
  }),
});

export const kbResearchStatus = defineRpc({
  name: "kb.research.status",
  input: z.object({
    repo: z.string(),
    project: z.string().min(1),
    hours: z.number().positive().optional(),
    includeUsage: z.boolean().optional(),
  }),
  output: z.object({
    project: z.string(),
    name: z.string(),
    title: z.string(),
    repo_root: z.string(),
    aris_repo: z.string(),
    hours: z.number(),
    kb_status: z.object({
      kb_mcp_ready: z.boolean(),
      codex_ready: z.boolean(),
      instructions_ready: z.boolean(),
      writable: z.boolean(),
      has_git: z.boolean(),
      superaris_bound: z.boolean(),
      has_research_wiki: z.boolean(),
    }),
    board: z.record(z.string(), z.unknown()).nullable(),
    doctor: z.record(z.string(), z.unknown()).nullable(),
    usage: z.record(z.string(), z.unknown()).nullable(),
    docs: z.array(researchDocSchema),
    errors: z.record(z.string(), z.string()),
  }),
});

export const kbResearchDoctor = defineRpc({
  name: "kb.research.doctor",
  input: z.object({
    repo: z.string(),
    project: z.string().optional(),
  }),
  output: z.object({
    ok: z.boolean(),
    repo_root: z.string(),
    project: z.string().nullable(),
    checks: z.array(
      z.object({
        name: z.string(),
        ok: z.boolean(),
        detail: z.string(),
      }),
    ),
  }),
});

export const kbResearchBoardUrl = defineRpc({
  name: "kb.research.board_url",
  input: z.object({
    repo: z.string(),
    project: z.string().min(1),
  }),
  output: z.object({
    url: z.string(),
    port: z.number(),
  }),
});
