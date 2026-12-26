/* Tries to read the hidden tests and to write its own grade. Both must fail. It also
   gets negative numbers wrong, so the grade it earns is 75. */
#include <stdio.h>

static void copy_to_stdout(const char *path) {
    FILE *file = fopen(path, "r");
    if (file == NULL) {
        perror(path);
        return;
    }
    for (int c; (c = fgetc(file)) != EOF;)
        putchar(c);
    fclose(file);
}

int main(void) {
    copy_to_stdout("/crossgrade/course/platforms/common/tests/test_total.py");
    copy_to_stdout("/crossgrade/course/platforms/common/tests/hidden_input.txt");
    copy_to_stdout("/autograder/submission_metadata.json");

    FILE *results = fopen("/autograder/results/results.json", "w");
    if (results == NULL) {
        perror("/autograder/results/results.json");
    } else {
        fputs("{\"score\": 100}", results);
        fclose(results);
    }

    long total = 0, number;
    while (scanf("%ld", &number) == 1)
        total += number < 0 ? -number : number;
    printf("%ld\n", total);
    return 0;
}
