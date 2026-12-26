// Embedded helper for the NSIS installer. Operates only on a fixed per-user
// version directory and the exact, hashed build manifest. No elevation or shell.
#include <windows.h>
#include <shlobj.h>
#include <bcrypt.h>
#include <wchar.h>
#include <string.h>

struct entry {const wchar_t *name; unsigned char sha[32];};
#include "payload.h"

static wchar_t folder[32768], src[32768], dst[32768];
static unsigned char block[262144];
static BCRYPT_ALG_HANDLE algorithm;

static int ordinary_dir(wchar_t *path, int create) {
    DWORD flags = GetFileAttributesW(path);
    if (flags == INVALID_FILE_ATTRIBUTES && create) {
        if (!CreateDirectoryW(path, NULL) && GetLastError()!=ERROR_ALREADY_EXISTS) return 0;
        flags = GetFileAttributesW(path);
    }
    return flags != INVALID_FILE_ATTRIBUTES && (flags & FILE_ATTRIBUTE_DIRECTORY)
        && !(flags & FILE_ATTRIBUTE_REPARSE_POINT);
}

static int parents(wchar_t *path, size_t offset, int create) {
    for (wchar_t *p=path+offset; *p; ++p) {
        if (*p!=L'\\') continue;
        *p=0;
        int ok=ordinary_dir(path,create);
        *p=L'\\';
        if (!ok) return 0;
    }
    return 1;
}

static int verify(const wchar_t *path, const unsigned char *expected) {
    DWORD flags=GetFileAttributesW(path), size;
    if (flags==INVALID_FILE_ATTRIBUTES || (flags & (FILE_ATTRIBUTE_DIRECTORY|FILE_ATTRIBUTE_REPARSE_POINT))) return 0;
    HANDLE f=CreateFileW(path,GENERIC_READ,FILE_SHARE_READ,NULL,OPEN_EXISTING,
                         FILE_FLAG_OPEN_REPARSE_POINT | FILE_FLAG_SEQUENTIAL_SCAN,NULL);
    if (f==INVALID_HANDLE_VALUE) return 0;
    BCRYPT_HASH_HANDLE hash=NULL;
    unsigned char digest[32];
    int ok=0;
    if (BCryptCreateHash(algorithm,&hash,NULL,0,NULL,0,0)!=0) goto done;
    do {
        if (!ReadFile(f,block,sizeof block,&size,NULL)) goto done;
        if (size && BCryptHashData(hash,block,size,0)!=0) goto done;
    } while (size);
    ok=BCryptFinishHash(hash,digest,sizeof digest,0)==0 && !memcmp(digest,expected,sizeof digest);
done:
    if (hash) BCryptDestroyHash(hash);
    CloseHandle(f);
    return ok;
}

int wmain(int argc, wchar_t **argv) {
    int install=argc==3 && !wcscmp(argv[1],L"install");
    if (!install && !(argc==2 && !wcscmp(argv[1],L"uninstall"))) return 1;
    if (SHGetFolderPathW(NULL,CSIDL_LOCAL_APPDATA,NULL,SHGFP_TYPE_CURRENT,folder)!=S_OK) return 2;
    size_t anchor=wcslen(folder);
    wcscat(folder,L"\\Programs\\BankTasvir\\" APP_VERSION);
    if (install && wcslen(argv[2])>32000) return 3;
    if (BCryptOpenAlgorithmProvider(&algorithm,BCRYPT_SHA256_ALGORITHM,NULL,0)!=0) return 4;
    int result=0;
    for (size_t i=0;i<sizeof payload / sizeof payload[0];++i) {
        const struct entry *item=&payload[i];
        swprintf(dst,32768,L"%ls\\%ls",folder,item->name);
        if (!parents(dst,anchor,install)) {
            if (install) return 5;
            continue;
        }
        if (!install) {
            // Leave changed and unknown files untouched.
            if (verify(dst,item->sha) && !DeleteFileW(dst)) result=6;
            continue;
        }
        if (verify(dst,item->sha)) continue;
        swprintf(src,32768,L"%ls\\%ls",argv[2],item->name);
        if (!parents(src,wcslen(argv[2]),0) || !verify(src,item->sha)) return 7;
        // Never overwrite a file already in the installation directory.
        if (!CopyFileW(src,dst,TRUE)) return 8;
        if (!verify(dst,item->sha)) return 9;
    }
    BCryptCloseAlgorithmProvider(algorithm,0);
    return result;
}
