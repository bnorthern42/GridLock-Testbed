! GridLock HPC Fixture: Fortran POSIX Threads via iso_c_binding (hpc_fortran_pthreads)
! Exercises: Fortran-to-C FFI call into pthreads_bridge.c for mutex contention
! and AB/BA deadlock inspection across Fortran/C mixed call stacks.
! Flags: --deadlock. Expected exit: 0 (normal, counter=150).
program hpc_fortran_pthreads
    use, intrinsic :: iso_c_binding, only: c_int
    implicit none

    interface
        function fortran_run_pthreads(deadlock_flag) bind(C, name="fortran_run_pthreads")
            import :: c_int
            integer(c_int), value :: deadlock_flag
            integer(c_int) :: fortran_run_pthreads
        end function fortran_run_pthreads
    end interface

    integer :: i, nargs
    integer(c_int) :: deadlock_flag, total
    character(len=64) :: arg

    deadlock_flag = 0_c_int
    nargs = command_argument_count()
    do i = 1, nargs
        call get_command_argument(i, arg)
        if (trim(arg) == '--deadlock') deadlock_flag = 1_c_int
    end do

    total = fortran_run_pthreads(deadlock_flag)

    ! CHECKPOINT: hpc_fortran_pthreads_done (total=150)
    write(*, '(A,I0,A,I0)') 'hpc_fortran_pthreads: counter=', total, ' deadlock=', deadlock_flag
end program hpc_fortran_pthreads
