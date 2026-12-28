#define _GNU_SOURCE
#include <fcntl.h>
#include <sched.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>
/* events: u32 dt_ns, u32 level word (absolute BCM bits). argv: file mask(hex) */
static inline uint64_t now(void){uint64_t v;__asm__ volatile("isb; mrs %0, cntvct_el0":"=r"(v));return v;}
int main(int c,char**v){
  uint32_t mask=strtoul(v[2],0,16); int f=open(v[1],O_RDONLY); struct stat s; fstat(f,&s);
  uint32_t*e=malloc(s.st_size); size_t got=0; while(got<(size_t)s.st_size){ssize_t r=read(f,(char*)e+got,s.st_size-got); if(r<=0)return 2; got+=r;}
  size_t n=s.st_size/8; mlockall(MCL_CURRENT);
  cpu_set_t cs; CPU_ZERO(&cs); CPU_SET(3,&cs); sched_setaffinity(0,sizeof cs,&cs);
  int g=open("/dev/gpiomem",O_RDWR|O_SYNC); volatile uint32_t*p=mmap(0,4096,PROT_READ|PROT_WRITE,MAP_SHARED,g,0);
  if(p==MAP_FAILED){perror("gpiomem");return 3;}
  uint64_t hz; __asm__("mrs %0, cntfrq_el0":"=r"(hz));
  uint32_t old=e[1]; p[7]=old&mask; p[10]=~old&mask;
  uint32_t fs[3]={p[0],p[1],p[2]};
  for(int i=0;i<28;i++) if(mask>>i&1){uint32_t x=p[i/10]; x&=~(7u<<(i%10*3)); x|=1u<<(i%10*3); p[i/10]=x;}
  uint64_t t0=now()+hz/100, ns=0; uint64_t late1=0,late5=0,maxl=0;
  for(size_t i=0;i<n;i++){ ns+=e[2*i]; uint64_t t=t0+(uint64_t)((__uint128_t)ns*hz/1000000000u);
    uint64_t q; while((q=now())<t); uint32_t w=e[2*i+1],d=(w^old)&mask;
    if(w&d)p[7]=w&d; if(~w&d)p[10]=~w&d; old=w;
    uint64_t l=q-t; if(l>maxl)maxl=l; if(l*1000000>hz)late1++; if(l*200000>hz)late5++; }
  p[0]=fs[0];p[1]=fs[1];p[2]=fs[2];
  printf("events=%zu late>1us=%lu late>5us=%lu max_late_us=%.1f timer_hz=%lu\n",n,late1,late5,maxl*1e6/hz,hz);
}
