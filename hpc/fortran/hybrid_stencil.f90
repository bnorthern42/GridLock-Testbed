! GridLock HPC Fixture: Fortran Hybrid MPI + OpenMP Stencil (hpc_fortran_hybrid_stencil)
! Exercises: MPI_THREAD_FUNNELED initialization, periodic ghost-cell exchange,
! OpenMP stencil sweeps, and deterministic global checksum (8256.000000).
! Flags: none (run with OMP_NUM_THREADS=2 mpirun -np 4). Expected exit: 0.
program hpc_fortran_hybrid_stencil
    use, intrinsic :: iso_fortran_env, only: real64
    use mpi
    use omp_lib
    implicit none

    integer, parameter :: n_local = 32
    real(real64), allocatable :: curr(:), next(:)
    integer :: rank, nprocs, provided, ierr, left, right, step, i
    integer :: status(MPI_STATUS_SIZE)
    real(real64) :: local_checksum, global_checksum

    call MPI_Init_thread(MPI_THREAD_FUNNELED, provided, ierr)
    call MPI_Comm_rank(MPI_COMM_WORLD, rank, ierr)
    call MPI_Comm_size(MPI_COMM_WORLD, nprocs, ierr)

    allocate(curr(0:n_local + 1), next(0:n_local + 1))
    curr = 0.0_real64
    next = 0.0_real64

    do i = 1, n_local
        curr(i) = real(rank * n_local + i, real64)
    end do

    left = mod(rank - 1 + nprocs, nprocs)
    right = mod(rank + 1, nprocs)

    do step = 1, 6
        call MPI_Sendrecv(curr(n_local), 1, MPI_DOUBLE_PRECISION, right, 1, &
                          curr(0), 1, MPI_DOUBLE_PRECISION, left, 1, &
                          MPI_COMM_WORLD, status, ierr)
        call MPI_Sendrecv(curr(1), 1, MPI_DOUBLE_PRECISION, left, 2, &
                          curr(n_local + 1), 1, MPI_DOUBLE_PRECISION, right, 2, &
                          MPI_COMM_WORLD, status, ierr)

        !$omp parallel do schedule(static)
        do i = 1, n_local
            next(i) = 0.25_real64 * curr(i - 1) + 0.5_real64 * curr(i) + 0.25_real64 * curr(i + 1)
        end do
        !$omp end parallel do

        curr(1:n_local) = next(1:n_local)
    end do

    local_checksum = 0.0_real64
    !$omp parallel do reduction(+:local_checksum)
    do i = 1, n_local
        local_checksum = local_checksum + curr(i)
    end do
    !$omp end parallel do

    call MPI_Allreduce(local_checksum, global_checksum, 1, MPI_DOUBLE_PRECISION, MPI_SUM, MPI_COMM_WORLD, ierr)

    ! CHECKPOINT: hpc_fortran_hybrid_done
    if (rank == 0) then
        write(*, '(A,I0,A,I0,A,F14.6)') &
            'hpc_fortran_hybrid_stencil: ranks=', nprocs, &
            ' provided=', provided, &
            ' checksum=', global_checksum
    end if

    deallocate(curr, next)
    call MPI_Finalize(ierr)
end program hpc_fortran_hybrid_stencil
