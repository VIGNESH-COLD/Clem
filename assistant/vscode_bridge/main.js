const vscode = require("vscode");
const fs = require("fs");
const path = require("path");

exports.activate = async function () {
    const requestPath = path.join(__dirname, "request.json");
    if (!fs.existsSync(requestPath)) return;
    const request = JSON.parse(fs.readFileSync(requestPath, "utf8"));
    const fail = reason => {
        if (!fs.existsSync(__dirname) || fs.existsSync(path.join(__dirname, "output"))) return;
        const pending = path.join(__dirname, "failure.tmp");
        fs.writeFileSync(pending, "Error: " + reason);
        fs.renameSync(pending, path.join(__dirname, "output"));
    };
    const folder = vscode.workspace.workspaceFolders?.[0];
    if (!folder || path.resolve(folder.uri.fsPath).toLowerCase() !== request.folder.toLowerCase()) return fail("VS Code opened a different workspace.");
    if (!vscode.workspace.isTrusted) return fail("VS Code workspace trust is required to run this task.");
    if (Date.now() > request.deadline) return;
    fs.unlinkSync(requestPath);
    const execution = new vscode.ProcessExecution(request.python, ["-I", request.worker, request.source, __dirname]);
    const task = new vscode.Task({type:"clem", request:__dirname}, folder, "Compile and run", "Clem", execution);
    task.presentationOptions = {panel:vscode.TaskPanelKind.New, reveal:vscode.TaskRevealKind.Always};
    const listener = vscode.tasks.onDidEndTask(event => {
        if (event.execution.task.definition.request !== __dirname) return;
        listener.dispose();
        fail("VS Code task ended without a worker result.");
    });
    try {
        await vscode.window.showTextDocument(vscode.Uri.file(request.source));
        await vscode.tasks.executeTask(task);
    } catch (error) {
        listener.dispose();
        fail("VS Code could not start the task: " + error.message);
    }
};
