export type Recipe = Record<string, string>;
export interface KitLayer { layer: string; mode?: string; svg: string; states?: string[] }
export function renderModularSvg(recipe: Recipe | null, state: string, uid: string, layers?: KitLayer[]): string;
