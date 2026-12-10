/* Exercise actual compiler-emitted Armv8-M code as well as hand-written probes.
 * -23 / 5 is -4 and -23 % 5 is -3, so the independent expected result is -7.
 */
__attribute__((used, noinline))
int cpu_compiler_arithmetic(int dividend, int divisor) {
    return dividend / divisor + dividend % divisor;
}
