// C interface of the runtime, for mutant_usd/native.py (ctypes).
#include "mrig.h"

#if defined(_WIN32)
#define MRIG_API extern "C" __declspec(dllexport)
#else
#define MRIG_API extern "C" __attribute__((visibility("default")))
#endif

using mrig::Program;

MRIG_API Program* mrig_open(const uint8_t* data, size_t size) {
    auto* program = new Program();
    if (!program->load(data, size)) {
        delete program;
        return nullptr;
    }
    return program;
}
MRIG_API void mrig_close(Program* program) { delete program; }

// All inputs in, all outputs out (one after the other, in program order). Returns the operations run.
MRIG_API int mrig_run(Program* program, const double* inputs, double* outputs) {
    for (size_t i = 0; i < program->inputs.size(); ++i) program->set(int(i), inputs[i]);
    const int ran = program->evaluate();
    for (size_t i = 0; i < program->outputs.size(); ++i) {
        const int size = program->output_size(int(i));
        std::memcpy(outputs, program->output(int(i)), size * sizeof(double));
        outputs += size;
    }
    return ran;
}
