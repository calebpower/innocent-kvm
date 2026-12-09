// Decompile every function that references an address in a range.
// Args: <output dir> <start address> <length in bytes, hex>
import java.io.*;
import java.util.*;
import ghidra.app.decompiler.*;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.*;
import ghidra.program.model.listing.Function;
import ghidra.program.model.symbol.*;

public class XrefFuncs extends GhidraScript {
    @Override
    public void run() throws Exception {
        String[] a = getScriptArgs();
        File out = new File(a[0]);
        out.mkdirs();
        Address s = toAddr(a[1]);
        AddressSet set = new AddressSet(s, s.add(Long.parseLong(a[2], 16) - 1));
        Set<Function> fs = new LinkedHashSet<>();
        AddressIterator it = currentProgram.getReferenceManager().getReferenceDestinationIterator(set, true);
        while (it.hasNext())
            for (Reference r : getReferencesTo(it.next())) {
                Function f = getFunctionContaining(r.getFromAddress());
                if (f != null) fs.add(f);
            }
        DecompInterface dec = new DecompInterface();
        dec.openProgram(currentProgram);
        for (Function f : fs) {
            DecompileResults r = dec.decompileFunction(f, 120, monitor);
            PrintWriter w = new PrintWriter(new File(out, f.getEntryPoint() + "_" + f.getName() + ".c"));
            w.println(r.decompileCompleted() ? r.getDecompiledFunction().getC() : "// failed");
            w.close();
        }
        println("XrefFuncs: " + fs.size() + " functions -> " + out);
    }
}
