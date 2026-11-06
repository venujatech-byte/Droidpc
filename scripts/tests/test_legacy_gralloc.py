"""Check capture buffers and delegation without Android or a camera."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class LegacyGrallocTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('cc'), 'A C compiler is required')
    def test_blob_shared_mapping_and_flexible_yuv(self):
        source = Path(__file__).resolve().parents[1] / 'native'
        check = r'''
#include "legacy_gralloc.c"
#include <assert.h>
static int seen;
static int fake_alloc(Alloc *a,int w,int h,int f,int u,Buffer *b,int *s) {
 assert(a && w==640 && h==480 && u==7);seen=f;*b=(Buffer)1;*s=640;return 0;
}
int main(void) {
 Alloc backend={0};backend.alloc=fake_alloc;Proxy device={0};device.original=&backend;
 Buffer b=NULL;int stride=0;void *address=NULL;
 assert(allocate(&device.base,640,480,FLEX_YUV,7,&b,&stride)==0);
 assert(seen==YV12 && stride==0);
 assert(allocate(&device.base,983046,1,BLOB,0,&b,&stride)==0);
 assert(stride==983046 && valid_blob(b)==0);
 assert(ftruncate(b->data[0],1)==-1);
 assert(lock_buffer(&HMI,b,0,0,0,stride,1,&address)==0);
 memset(address,0x5a,stride);
 assert(release(&device.base,b)==-EBUSY);
 Handle *clone=malloc(sizeof(Handle)+4*sizeof(int));memcpy(clone,b,sizeof(Handle)+4*sizeof(int));
 clone->data[0]=dup(b->data[0]);
 assert(register_buffer(&HMI,clone)==0);
 void *second=NULL;
 assert(lock_buffer(&HMI,clone,0,0,0,stride,1,&second)==0);
 assert(((unsigned char*)second)[stride-1]==0x5a);
 assert(lock_buffer(&HMI,b,0,0,0,stride+1,1,&address)==-EINVAL);
 assert(unlock_buffer(&HMI,clone)==0 && unlock_buffer(&HMI,b)==0);
 assert(unlock_buffer(&HMI,b)==-EINVAL);
 assert(release(&device.base,clone)==0 && release(&device.base,b)==0);
 assert(allocate(&device.base,MAX_BLOB+1,1,BLOB,0,&b,&stride)==-EINVAL);
 assert(allocate(&device.base,4,2,BLOB,0,&b,&stride)==-EINVAL);
 return 0;
}
'''
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'check.c').write_text(check)
            subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror',
                            '-I', str(source), str(root / 'check.c'), '-ldl', '-pthread',
                            '-o', str(root / 'check')], check=True)
            subprocess.run([str(root / 'check')], check=True)
