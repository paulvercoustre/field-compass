/**
 * Reading XLSForm (XPath) expressions: a form's `choice_filter` and
 * `relevant`, and a custom check's formula. Both use one parser, so the
 * check editor and the answers view read `${q}`, `selected(…)`, `and`/`or`
 * and arithmetic the same way the backend does (backend/forms/xpath.py).
 *
 * Precedence, loosest first: or, and, comparison (one per level, as the
 * check language allows), + -, * div mod, unary minus.
 */

export type XValue = string | number;

export type XNode =
  | { kind: 'literal'; value: XValue }
  | { kind: 'ref'; name: string }
  | { kind: 'column'; name: string }
  | { kind: 'call'; name: string; args: XNode[] }
  | { kind: 'binary'; op: string; left: XNode; right: XNode }
  | { kind: 'negate'; operand: XNode };

class XPathSyntaxError extends Error {}

export const COMPARISONS = ['=', '!=', '<', '<=', '>', '>='];

const TOKEN =
  /\s*(?:(\$\{[^}]+\})|('[^']*'|"[^"]*")|(\d+(?:\.\d+)?)|(!=|<=|>=|==|=|<|>|\(|\)|,|\+|-|\*|\/)|([A-Za-z_][\w.:-]*)|(\S))/y;

function tokenize(expression: string): string[] {
  const tokens: string[] = [];
  TOKEN.lastIndex = 0;
  while (TOKEN.lastIndex < expression.length) {
    const match = TOKEN.exec(expression);
    if (!match) break;
    if (match[6] !== undefined) throw new XPathSyntaxError(`Unexpected "${match[6]}"`);
    const token = match.slice(1, 6).find((t) => t !== undefined);
    if (token !== undefined) tokens.push(token === '==' ? '=' : token);
  }
  return tokens;
}

export function parseXPath(expression: string): XNode {
  const tokens = tokenize(expression);
  let at = 0;
  const peek = () => tokens[at];
  const take = (expected?: string) => {
    const token = tokens[at++];
    if (token === undefined || (expected !== undefined && token !== expected)) {
      throw new XPathSyntaxError(expected ? `Expected "${expected}"` : 'Unexpected end');
    }
    return token;
  };

  const primary = (): XNode => {
    const token = take();
    if (token === '(') {
      const inner = or();
      take(')');
      return inner;
    }
    if (token.startsWith('${')) return { kind: 'ref', name: token.slice(2, -1).trim() };
    if (token.startsWith("'") || token.startsWith('"')) return { kind: 'literal', value: token.slice(1, -1) };
    if (/^\d/.test(token)) return { kind: 'literal', value: Number(token) };
    if (/^[A-Za-z_]/.test(token)) {
      if (peek() === '(') {
        take('(');
        const args: XNode[] = [];
        if (peek() !== ')') {
          args.push(or());
          while (peek() === ',') {
            take(',');
            args.push(or());
          }
        }
        take(')');
        return { kind: 'call', name: token, args };
      }
      return { kind: 'column', name: token };
    }
    throw new XPathSyntaxError(`Unexpected "${token}"`);
  };
  const unary = (): XNode => {
    if (peek() === '-') {
      take();
      return { kind: 'negate', operand: unary() };
    }
    return primary();
  };
  const multiplicative = (): XNode => {
    let node = unary();
    while (peek() === '*' || peek() === '/' || peek() === 'div' || peek() === 'mod') {
      const token = take();
      node = { kind: 'binary', op: token === '/' ? 'div' : token, left: node, right: unary() };
    }
    return node;
  };
  const additive = (): XNode => {
    let node = multiplicative();
    while (peek() === '+' || peek() === '-') {
      const op = take();
      node = { kind: 'binary', op, left: node, right: multiplicative() };
    }
    return node;
  };
  const comparison = (): XNode => {
    const left = additive();
    const op = peek();
    if (op && COMPARISONS.includes(op)) {
      take();
      return { kind: 'binary', op, left, right: additive() };
    }
    return left;
  };
  const and = (): XNode => {
    let node = comparison();
    while (peek() === 'and') {
      take();
      node = { kind: 'binary', op: 'and', left: node, right: comparison() };
    }
    return node;
  };
  const or = (): XNode => {
    let node = and();
    while (peek() === 'or') {
      take();
      node = { kind: 'binary', op: 'or', left: node, right: and() };
    }
    return node;
  };

  if (tokens.length === 0) throw new XPathSyntaxError('Empty expression');
  const tree = or();
  if (at < tokens.length) throw new XPathSyntaxError(`Unexpected "${tokens[at]}"`);
  return tree;
}

/** The question names an expression reads, in order of first use. */
export function referencedQuestions(expression: string): string[] {
  const names: string[] = [];
  const visit = (node: XNode) => {
    if (node.kind === 'ref' && !names.includes(node.name)) names.push(node.name);
    if (node.kind === 'call') node.args.forEach(visit);
    if (node.kind === 'binary') {
      visit(node.left);
      visit(node.right);
    }
    if (node.kind === 'negate') visit(node.operand);
  };
  try {
    visit(parseXPath(expression));
  } catch {
    return [];
  }
  return names;
}
