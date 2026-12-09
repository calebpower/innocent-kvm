// Decompile the functions at the given addresses, and optionally their callees.
// Args: <output dir> <depth of callees to follow> <address>...
import java.io.*;
import java.util.*;
import ghidra.app.decompiler.*;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.listing.Function;

public class DumpAddr extends GhidraScript {
    @Override
    public void run() throws Exception {
        String[] a = getScriptArgs();
        File out = new File(a[0]);
        out.mkdirs();
        int depth = Integer.parseInt(a[1]);
        Map<Function, Integer> todo = new LinkedHashMap<>();
        for (int i = 2; i < a.length; i++) {
            Function f = getFunctionContaining(toAddr(a[i]));
            if (f != null) todo.put(f, 0);
            else println("no function at " + a[i]);
        }
        DecompInterface dec = new DecompInterface();
        dec.openProgram(currentProgram);
        Set<Function> done = new HashSet<>();
        while (!todo.isEmpty()) {
            Function f = todo.keySet().iterator().next();
            int d = todo.remove(f);
            if (!done.add(f) || f.isThunk() || f.isExternal()) continue;
            DecompileResults r = dec.decompileFunction(f, 120, monitor);
            PrintWriter w = new PrintWriter(new File(out, f.getEntryPoint() + "_" + f.getName() + ".c"));
            w.println("// callers: " + f.getCallingFunctions(monitor).size());
            w.println(r.decompileCompleted() ? r.getDecompiledFunction().getC() : "// failed: " + r.getErrorMessage());
            w.close();
            if (d < depth)
                for (Function c : f.getCalledFunctions(monitor))
                    if (!done.contains(c)) todo.putIfAbsent(c, d + 1);
        }
        println("DumpAddr: " + done.size() + " functions -> " + out);
    }
}
