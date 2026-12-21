! GridLock HPC Fixture: Fortran Caliper Profiling Hook (hpc_fortran_caliper)
! Exercises: preprocessed .F90 #ifdef USE_CALIPER region hooks comparing
! column-major friendly jki vs row-major ijk matrix multiplication loop orders.
! Compiles cleanly without Caliper. Flags: none. Expected exit: 0.
program hpc_fortran_caliper_stencil
    use, intrinsic :: iso_fortran_env, only: real64
#ifdef USE_CALIPER
    use caliper_mod
#endif
    implicit none

    integer, parameter :: n = 32
    real(real64) :: a(n, n), b(n, n), c_col(n, n), c_row(n, n)
    integer :: i, j, k
    real(real64) :: sum_col, sum_row

    do j = 1, n
        do i = 1, n
            a(i, j) = real(mod(i + j, 7) + 1, real64) * 0.25_real64
            b(i, j) = real(mod(i * 2 + j, 5) + 1, real64) * 0.5_real64
        end do
    end do

    c_col = 0.0_real64
#ifdef USE_CALIPER
    call cali_begin_region("fortran_matmul_jki")
#endif
    do j = 1, n
        do k = 1, n
            do i = 1, n
                c_col(i, j) = c_col(i, j) + a(i, k) * b(k, j)
            end do
        end do
    end do
#ifdef USE_CALIPER
    call cali_end_region("fortran_matmul_jki")
#endif

    c_row = 0.0_real64
#ifdef USE_CALIPER
    call cali_begin_region("fortran_matmul_ijk")
#endif
    do i = 1, n
        do j = 1, n
            do k = 1, n
                c_row(i, j) = c_row(i, j) + a(i, k) * b(k, j)
            end do
        end do
    end do
#ifdef USE_CALIPER
    call cali_end_region("fortran_matmul_ijk")
#endif

    sum_col = sum(c_col)
    sum_row = sum(c_row)

    ! CHECKPOINT: hpc_fortran_caliper_done
    write(*, '(A,I0,A,F12.4,A,F12.4)') 'hpc_fortran_caliper: n=', n, ' jki_sum=', sum_col, ' ijk_sum=', sum_row
end program hpc_fortran_caliper_stencil
