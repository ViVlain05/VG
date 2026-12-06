// VG.app launcher (native). macOS attributes Full Disk Access to the *responsible* process.
// A shell-script CFBundleExecutable makes /bin/bash responsible, so the VG.app grant never applied.
// This binary IS VG.app, so its own reads of Safari's cookie file use VG's grant. Python (which
// disclaims responsibility) only reads the mirrored copy in Application Support.
#include <errno.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <pwd.h>
#include <fcntl.h>
#include <pthread.h>
#include <signal.h>
#include <spawn.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

extern char **environ;
static char HOME[1024], LOGF[1200], SUP[1200], SRC[1400], DST[1400], TMP[1400], STATUS[1400];
static pid_t child = 0;

static void logline(const char *fmt, ...) {
    FILE *f = fopen(LOGF, "a"); if (!f) return;
    time_t t = time(NULL); char ts[32]; strftime(ts, sizeof ts, "%Y-%m-%d %H:%M:%S", localtime(&t));
    fprintf(f, "[%s] [cookie-sync] ", ts);
    va_list ap; va_start(ap, fmt); vfprintf(f, fmt, ap); va_end(ap);
    fputc('\n', f); fclose(f);
}

static void set_status(const char *state, int err) {
    char tmp[1500]; snprintf(tmp, sizeof tmp, "%s.tmp", STATUS);
    FILE *f = fopen(tmp, "w"); if (!f) return;
    fprintf(f, "{\"state\": \"%s\", \"errno\": %d, \"ts\": %ld}\n", state, err, (long)time(NULL));
    fclose(f); rename(tmp, STATUS);
}

static int copy_once(void) {  // 0 ok/unchanged, else errno
    int in = open(SRC, O_RDONLY);
    if (in < 0) return errno ? errno : EIO;
    struct stat ss, ds;
    if (fstat(in, &ss) != 0) { int e = errno; close(in); return e; }
    if (stat(DST, &ds) == 0 && ds.st_size == ss.st_size &&
        ds.st_mtimespec.tv_sec == ss.st_mtimespec.tv_sec &&
        ds.st_mtimespec.tv_nsec == ss.st_mtimespec.tv_nsec) { close(in); return 0; }
    int out = open(TMP, O_WRONLY | O_CREAT | O_TRUNC, 0600);
    if (out < 0) { int e = errno; close(in); return e; }
    char buf[65536]; ssize_t n; int e = 0;
    while ((n = read(in, buf, sizeof buf)) > 0) {
        if (write(out, buf, (size_t)n) != n) { e = errno ? errno : EIO; break; }
    }
    if (n < 0) e = errno;
    struct timespec tv[2] = { ss.st_atimespec, ss.st_mtimespec };
    if (!e) futimens(out, tv);
    close(out); close(in);
    if (e) { unlink(TMP); return e; }
    if (rename(TMP, DST) != 0) return errno;
    return 0;
}

static void *sync_loop(void *arg) {
    (void)arg; int last = -1; time_t last_ok_log = 0;
    for (;;) {
        int e = copy_once();
        if (e != last) {
            if (e == 0) { logline("ok: Safari cookies mirrored"); set_status("ok", 0); }
            else if (e == EPERM || e == EACCES) {
                logline("DENIED (%s): VG.app has no Full Disk Access for this build -> remove VG from "
                        "Full Disk Access and add it again", strerror(e));
                set_status("denied", e);
            } else { logline("error: %s", strerror(e)); set_status(e == ENOENT ? "missing" : "error", e); }
            last = e;
        } else if (e == 0 && time(NULL) - last_ok_log > 3600) { set_status("ok", 0); last_ok_log = time(NULL); }
        sleep(e == 0 ? 3 : 15);
    }
    return NULL;
}

static void on_sig(int s) { if (child > 0) kill(child, s); }

int main(void) {
    const char *h = getenv("HOME");
    if (!h || !*h) { struct passwd *pw = getpwuid(getuid()); h = pw ? pw->pw_dir : "/tmp"; }
    snprintf(HOME, sizeof HOME, "%s", h);
    snprintf(LOGF, sizeof LOGF, "%s/Library/Logs/VG.log", HOME);
    snprintf(SUP, sizeof SUP, "%s/Library/Application Support/VG", HOME);
    snprintf(SRC, sizeof SRC, "%s/Library/Containers/com.apple.Safari/Data/Library/Cookies/Cookies.binarycookies", HOME);
    snprintf(DST, sizeof DST, "%s/safari.binarycookies", SUP);
    snprintf(TMP, sizeof TMP, "%s/safari.binarycookies.tmp", SUP);
    snprintf(STATUS, sizeof STATUS, "%s/cookie_sync.json", SUP);
    char d[1300];
    snprintf(d, sizeof d, "%s/Library", HOME); mkdir(d, 0700);
    snprintf(d, sizeof d, "%s/Library/Application Support", HOME); mkdir(d, 0755);
    snprintf(d, sizeof d, "%s/Library/Logs", HOME); mkdir(d, 0755); mkdir(SUP, 0755);

    setenv("PATH", "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin", 1);
    if (!getenv("LANG")) setenv("LANG", "ru_RU.UTF-8", 1);
    setenv("PYTHONUNBUFFERED", "1", 1); setenv("PYTHONDONTWRITEBYTECODE", "1", 1);
    setenv("HF_HUB_DISABLE_TELEMETRY", "1", 1);

    // Portable build (a VG.app for anyone): Python and the code live in Contents/Resources, boot.py copies the code
    // to Application Support (writable, so updates work) and runs it. Dev build: the git checkout ~/VG.
    char exe[1400], real[1400], res[1500], py[1600], mainpy[1600], ROOT[1500];
    uint32_t sz = sizeof exe;
    int portable = 0;
    if (_NSGetExecutablePath(exe, &sz) == 0 && realpath(exe, real)) {
        char *s = strrchr(real, '/'); if (s) *s = 0;                    // .../Contents/MacOS
        snprintf(res, sizeof res, "%s/../Resources", real);
        snprintf(py, sizeof py, "%s/python/bin/python3", res);
        portable = access(py, X_OK) == 0;
    }
    if (portable) {
        snprintf(mainpy, sizeof mainpy, "%s/boot.py", res);
        snprintf(ROOT, sizeof ROOT, "%s", SUP);
    } else {
        snprintf(ROOT, sizeof ROOT, "%s/VG", HOME);
        snprintf(py, sizeof py, "%s/.venv/bin/python", ROOT); snprintf(mainpy, sizeof mainpy, "%s/app/main.py", ROOT);
    }
    if (chdir(ROOT) != 0) return 1;
    { FILE *f = fopen(LOGF, "a"); if (f) { time_t t = time(NULL); char ts[32];
      strftime(ts, sizeof ts, "%Y-%m-%d %H:%M:%S", localtime(&t)); fprintf(f, "=== VG start %s\n", ts); fclose(f); } }

    pthread_t th; pthread_create(&th, NULL, sync_loop, NULL);
    // give the first copy a moment so Python starts with fresh cookies
    usleep(300 * 1000);

    signal(SIGTERM, on_sig); signal(SIGINT, on_sig); signal(SIGHUP, on_sig);
    posix_spawn_file_actions_t fa; posix_spawn_file_actions_init(&fa);
    posix_spawn_file_actions_addopen(&fa, 1, LOGF, O_WRONLY | O_CREAT | O_APPEND, 0644);
    posix_spawn_file_actions_adddup2(&fa, 1, 2);
    char *argv[] = { py, mainpy, NULL };
    if (posix_spawn(&child, py, &fa, NULL, argv, environ) != 0) return 1;
    int st; while (waitpid(child, &st, 0) < 0 && errno == EINTR) {}
    return 0;
}
