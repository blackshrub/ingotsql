declare module '*.md' { export function compiledContent(): Promise<string>; export function getHeadings(): { depth: number; slug: string; text: string }[]; }
