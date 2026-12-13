// Parse TypeScript without importing or executing a test. Use the locked compiler
// from the checkout, even when this script lives under the shared Git directory.
const fs = require("node:fs");
const ts = require(require.resolve("typescript", { paths: [process.cwd()] }));

function index([path, source]) {
  const file = ts.createSourceFile(path, source, ts.ScriptTarget.Latest, true);
  if (file.parseDiagnostics.length) throw Error("Cannot parse " + path);
  const tests = Object.create(null);
  const helpers = Object.create(null);
  const setup = [];
  function record(node) {
    const uses = new Set();
    function visit(n) {
      if (ts.isIdentifier(n)) uses.add(n.text);
      ts.forEachChild(n, visit);
    }
    visit(node);
    return [node.getText(file), [...uses]];
  }
  for (const stmt of file.statements) {
    const call = ts.isExpressionStatement(stmt) && stmt.expression;
    if (call && ts.isCallExpression(call) &&
        /^(test|it)(\.(skip|todo|only))?$/.test(call.expression.getText(file))) {
      const title = call.arguments[0];
      if (!title || !ts.isStringLiteralLike(title) || title.text in tests)
        throw Error("Dynamic or duplicate test name in " + path);
      tests[title.text] = record(stmt);
    } else if (ts.isFunctionDeclaration(stmt) && stmt.name) {
      helpers[stmt.name.text] = record(stmt);
    } else if (ts.isImportDeclaration(stmt) && stmt.importClause) {
      const clause = stmt.importClause;
      const bindings = clause.namedBindings;
      const origin = stmt.moduleSpecifier.getText(file);
      if (clause.name) helpers[clause.name.text] = [origin + ":default", []];
      if (bindings && ts.isNamedImports(bindings)) {
        for (const b of bindings.elements) helpers[b.name.text] = [origin + ":" + b.getText(file), []];
      } else if (bindings) helpers[bindings.name.text] = [origin + ":*", []];
    } else {
      setup.push(record(stmt));
    }
  }
  return { tests, helpers, setup };
}
process.stdout.write(JSON.stringify(JSON.parse(fs.readFileSync(0, "utf8")).map(index)));
