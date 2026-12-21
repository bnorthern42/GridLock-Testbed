! GridLock HPC Fixture: Fortran OpenMP Parallel Regions (hpc_fortran_omp_parallel)
! Exercises: !$omp parallel do reduction, explicit !$omp barrier, !$omp task
! with atomic updates, and !$omp threadprivate storage (tls_tag).
! Flags: none (control threads via OMP_NUM_THREADS). Expected exit: 0.
program hpc_fortran_omp_parallel
    use, intrinsic :: iso_fortran_env, only: real64
    use omp_lib
    implicit none

    integer, parameter :: n = 64
    real(real64) :: arr(n)
    real(real64) :: reduction_sum
    integer :: i, t, task_total, local_sq
    integer, save :: tls_tag = 0
    !$omp threadprivate(tls_tag)

    do i = 1, n
        arr(i) = real(i, real64)
    end do

    reduction_sum = 0.0_real64
    task_total = 0

    !$omp parallel default(none) shared(arr, reduction_sum, task_total) private(i, t, local_sq)
        tls_tag = (omp_get_thread_num() + 1) * 10

        !$omp do reduction(+:reduction_sum) schedule(static)
        do i = 1, n
            reduction_sum = reduction_sum + arr(i) * 2.0_real64
        end do
        !$omp end do

        ! CHECKPOINT: hpc_fortran_omp_barrier
        !$omp barrier

        !$omp single
        do t = 1, 4
            !$omp task firstprivate(t) shared(task_total) private(local_sq)
                local_sq = t * t
                !$omp atomic
                task_total = task_total + local_sq
            !$omp end task
        end do
        !$omp taskwait
        !$omp end single
    !$omp end parallel

    ! CHECKPOINT: hpc_fortran_omp_done (reduction_sum=4160.0, task_total=30)
    write(*, '(A,F10.2,A,I0)') 'hpc_fortran_omp_parallel: reduction_sum=', reduction_sum, ' task_total=', task_total
end program hpc_fortran_omp_parallel
