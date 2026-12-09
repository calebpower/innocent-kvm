// Decompile every function that references a string matching a regex.
// Args: <output dir> <regex>
import java.io.*;
import java.util.*;
import java.util.regex.*;
import ghidra.app.decompiler.*;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.data.StringDataInstance;
import ghidra.program.model.listing.*;
import ghidra.program.model.symbol.Reference;

public class DumpFuncs extends GhidraScript {
    @Override
    public void run() throws Exception {
        String[] a = getScriptArgs();
        File out = new File(a[0]);
        out.mkdirs();
        Pattern pat = Pattern.compile(a[1]);
        Map<Function, Set<String>> hits = new LinkedHashMap<>();
        PrintWriter orphans = new PrintWriter(new File(out, "_strings_without_function.txt"));
        DataIterator it = currentProgram.getListing().getDefinedData(true);
        while (it.hasNext()) {
            Data d = it.next();
            StringDataInstance s = StringDataInstance.getStringDataInstance(d);
            if (s == null || s == StringDataInstance.NULL_INSTANCE) continue;
            String v = s.getStringValue();
            if (v == null || !pat.matcher(v).find()) continue;
            boolean any = false;
            for (Reference r : getReferencesTo(d.getAddress())) {
                Function f = getFunctionContaining(r.getFromAddress());
                if (f == null) continue;
                any = true;
                hits.computeIfAbsent(f, k -> new TreeSet<>()).add(v.trim());
            }
            if (!any) orphans.println(d.getAddress() + "  " + v.trim());
        }
        orphans.close();
        DecompInterface dec = new DecompInterface();
        dec.openProgram(currentProgram);
        PrintWriter idx = new PrintWriter(new File(out, "_index.txt"));
        for (Map.Entry<Function, Set<String>> e : hits.entrySet()) {
            Function f = e.getKey();
            DecompileResults r = dec.decompileFunction(f, 120, monitor);
            String name = f.getEntryPoint() + "_" + f.getName();
            idx.println(name + "  size=" + f.getBody().getNumAddresses() + "  " + e.getValue());
            PrintWriter w = new PrintWriter(new File(out, name + ".c"));
            w.println("// " + name);
            for (String s : e.getValue()) w.println("// str: " + s);
            w.println(r.decompileCompleted() ? r.getDecompiledFunction().getC() : "// decompile failed: " + r.getErrorMessage());
            w.close();
        }
        idx.close();
        println("DumpFuncs: " + hits.size() + " functions -> " + out);
    }
}
