/* Portable's bounded DOS probes. Build with vbcc +aos68k -cpu=68000. */
#include <dos/dosextens.h>
#include <dos/var.h>
#include <proto/dos.h>
#include <proto/exec.h>
#include <stdio.h>
#include <string.h>

#define SUPPORTED 0
#define RESTRICTED 5
#define UNWRITABLE 10
#define UNKNOWN 20

/* Menu basenames are capped at 30 bytes. Include the numbered and QR art
 * suffixes. The two payloads of equal prefix expose 30-byte name aliasing. */
static const char *const names[] = {
    "policy",
    "012345678901234567890123456789.run",
    "012345678901234567890123456789.txt",
    "012345678901234567890123456789.iff",
    "012345678901234567890123456789-2.iff",
    "012345678901234567890123456789-QR.iff"
};
#define NAME_COUNT (sizeof(names) / sizeof(names[0]))

static LONG write_byte(const char *name, char value)
{
    BPTR file = Open((STRPTR)name, MODE_NEWFILE);
    LONG error;

    if (!file)
        return IoErr() ? IoErr() : ERROR_ACTION_NOT_KNOWN;
    error = 0;
    if (Write(file, &value, 1) != 1)
        error = IoErr() ? IoErr() : ERROR_ACTION_NOT_KNOWN;
    if (!Close(file) && !error)
        error = IoErr() ? IoErr() : ERROR_ACTION_NOT_KNOWN;
    return error;
}

static int matches_byte(const char *name, char value)
{
    BPTR file = Open((STRPTR)name, MODE_OLDFILE);
    char bytes[2];
    LONG length;

    if (!file)
        return -1;
    length = Read(file, bytes, sizeof(bytes));
    Close(file);
    if (length < 0)
        return -1;
    return length == 1 && bytes[0] == value;
}

static int unwritable(LONG error)
{
    return error == ERROR_DISK_WRITE_PROTECTED || error == ERROR_WRITE_PROTECTED
        || error == ERROR_DISK_FULL || error == ERROR_DELETE_PROTECTED;
}

static int check_names(BPTR drawer, struct FileInfoBlock *fib,
                       char stored[NAME_COUNT][108], unsigned *count)
{
    unsigned item, match, seen = 0;
    int status = SUPPORTED;
    int independent;

    for (item = 0; item < NAME_COUNT; ++item) {
        LONG error = write_byte(names[item], 'A' + item);
        if (error) {
            if (unwritable(error) || item == 0)
                status = UNWRITABLE;
            else if (error == ERROR_INVALID_COMPONENT_NAME || error == ERROR_LINE_TOO_LONG
                     || error == ERROR_OBJECT_NOT_FOUND)
                status = RESTRICTED;
            else
                status = UNKNOWN;
            break;
        }
    }

    if (!Examine(drawer, fib))
        return UNKNOWN;
    while (*count < NAME_COUNT && ExNext(drawer, fib)) {
        if (!memchr(fib->fib_FileName, 0, sizeof(fib->fib_FileName)))
            return UNKNOWN;
        strcpy(stored[*count], (char *)fib->fib_FileName);
        ++*count;
        for (match = 0; match < NAME_COUNT; ++match) {
            if (!strcmp(stored[*count - 1], names[match]))
                seen |= 1U << match;
        }
    }
    if (*count < NAME_COUNT && IoErr() != ERROR_NO_MORE_ENTRIES)
        return UNKNOWN;
    if (status != SUPPORTED)
        return status;
    for (item = 0; item < NAME_COUNT; ++item) {
        independent = matches_byte(names[item], 'A' + item);
        if (independent == 0)
            return RESTRICTED;
        if (independent < 0)
            return UNKNOWN;
    }
    /* An API can shorten enumerated names even when lookup keeps them distinct. */
    return seen == (1U << NAME_COUNT) - 1 ? SUPPORTED : UNKNOWN;
}

static int usable_file(const char *name, struct FileInfoBlock *fib)
{
    BPTR file = Lock((STRPTR)name, ACCESS_READ);
    int usable;

    if (!file)
        return IoErr() == ERROR_OBJECT_NOT_FOUND;
    usable = Examine(file, fib) && fib->fib_DirEntryType < 0
        && !(fib->fib_Protection & (FIBF_WRITE | FIBF_DELETE));
    UnLock(file);
    return usable;
}

static int probe(int share)
{
    char stored[NAME_COUNT][108];
    unsigned count = 0;
    char name[24];
    struct FileInfoBlock *fib = AllocDosObject(DOS_FIB, NULL);
    struct DateStamp time;
    BPTR base, drawer, original;
    int status = UNKNOWN;
    unsigned i;

    if (!fib)
        return UNKNOWN;
    base = Lock((STRPTR)(share ? "MiSTer:" : "WHDSaves:Favorites"), ACCESS_READ);
    if (!base && !share && IoErr() == ERROR_OBJECT_NOT_FOUND)
        base = Lock((STRPTR)"WHDSaves:", ACCESS_READ);
    if (!base)
        goto done;
    if (!Examine(base, fib) || fib->fib_DirEntryType <= 0)
        goto release_base;

    original = CurrentDir(base);
    if (share && (!usable_file("Amiga_vadjust.dat", fib) || !usable_file("ags_current", fib)))
        goto restore;
    DateStamp(&time);
    sprintf(name, "AVP-%08lx-%04lx", (unsigned long)FindTask(NULL),
            (unsigned long)time.ds_Tick & 0xffffUL);
    drawer = CreateDir((STRPTR)name);
    if (!drawer) {
        if (unwritable(IoErr()))
            status = UNWRITABLE;
        goto restore;
    }
    CurrentDir(drawer);
    if (share) {
        status = write_byte(names[0], 'A') ? UNWRITABLE : SUPPORTED;
    } else {
        status = check_names(drawer, fib, stored, &count);
    }

    /* Requests can alias a shorter actual entry. Try both known requested
     * names and entries enumerated in the drawer we just created. */
    for (i = 0; i < NAME_COUNT; ++i)
        DeleteFile((STRPTR)names[i]);
    for (i = 0; i < count; ++i) {
        /* Scope deletion to the known names and their truncated forms. */
        unsigned item;
        size_t length = strlen(stored[i]);

        for (item = 1; item < NAME_COUNT; ++item) {
            if (length >= 30 && !strncmp(stored[i], names[item], length)) {
                DeleteFile((STRPTR)stored[i]);
                break;
            }
        }
    }
    CurrentDir(base);
    UnLock(drawer);
    if (!DeleteFile((STRPTR)name)) {
        printf("Warning: Remove the Portable test drawer %s after closing AmigaVision.\n", name);
        status = UNKNOWN;
    }
restore:
    CurrentDir(original);
release_base:
    UnLock(base);
done:
    FreeDosObject(DOS_FIB, fib);
    return status;
}

static void print_choice(const char *path, int platform)
{
    char bytes[24];
    BPTR file = Open((STRPTR)path, MODE_OLDFILE);
    LONG length = -1;

    if (file) {
        length = Read(file, bytes, sizeof(bytes));
        Close(file);
    }
    if (length < 0) {
        puts("read-error");
        return;
    }
    /* Accept an exact lowercase token, optionally followed by a single LF. */
    if (length && bytes[length - 1] == '\n')
        --length;
    if (!length) {
        puts("empty");
        return;
    }
    if (length >= sizeof(bytes) - 1) {
        puts("malformed");
        return;
    }
    bytes[length] = 0;
    if (strspn(bytes, "abcdefghijklmnopqrstuvwxyz") != length)
        puts("malformed");
    else if (!strcmp(bytes, "mister")
             || (platform && (!strcmp(bytes, "amiga") || !strcmp(bytes, "uae")
                              || !strcmp(bytes, "pocket")))
             || (!platform && (!strcmp(bytes, "auto") || !strcmp(bytes, "disabled"))))
        puts(bytes);
    else
        puts("unrecognised");
}

static int release_guard(void)
{
    static const char marker[] = "Portable-session";
    char value[sizeof(marker) + 1];

    if (GetVar("disable_vadjust", value, sizeof(value), GVF_GLOBAL_ONLY)
        != sizeof(marker) - 1 || strcmp(value, marker))
        return SUPPORTED;
    /* V47 DeleteVar can leave an empty external-link entry in ENV:.
     * Stock title wrappers test existence, so remove the owned file. */
    return DeleteFile("ENV:disable_vadjust") ? SUPPORTED : UNKNOWN;
}

int main(int argc, char **argv)
{
    struct Process *process = (struct Process *)FindTask(NULL);
    APTR window = process->pr_WindowPtr;
    int status = UNKNOWN;

    /* A missing or ejected volume must not raise a DOS requester. */
    process->pr_WindowPtr = (APTR)-1;
    if (argc == 2 && !strcmp(argv[1], "favourites"))
        status = probe(0);
    else if (argc == 2 && !strcmp(argv[1], "share"))
        status = probe(1);
    else if (argc == 2 && !strcmp(argv[1], "unguard"))
        status = release_guard();
    else if (argc == 2 && !strcmp(argv[1], "setting")) {
        print_choice("ENV:AVSPortableVAdjust", 0);
        status = SUPPORTED;
    } else if (argc == 3 && !strcmp(argv[1], "platform")) {
        print_choice(argv[2], 1);
        status = SUPPORTED;
    }
    process->pr_WindowPtr = window;
    return status;
}
