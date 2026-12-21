! GridLock HPC Fixture: Fortran MPI Ring Halo Exchange (hpc_fortran_mpi_halo)
! Exercises: derived-type rank state inspection, IEEE quiet NaN injection,
! asymmetric allocatable rank buffers, and MPI deadlock/mismatch fault modes.
! Flags: --deadlock, --mismatch, --nan. Expected exit: 0 (normal / --nan).
program hpc_fortran_mpi_halo
    use, intrinsic :: iso_fortran_env, only: real64
    use, intrinsic :: ieee_arithmetic, only: ieee_value, ieee_quiet_nan, ieee_is_nan
    use mpi
    implicit none

    type :: rank_domain_t
        integer :: rank
        integer :: size
        integer :: left_rank
        integer :: right_rank
        real(real64) :: left_ghost
        real(real64) :: right_ghost
        real(real64) :: local_cells(8)
    end type rank_domain_t

    type(rank_domain_t) :: dom
    real(real64), allocatable :: rank_heap(:)
    integer :: ierr, i, nargs, status(MPI_STATUS_SIZE)
    integer :: val
    logical :: opt_deadlock, opt_mismatch, opt_nan
    character(len=64) :: arg
    real(real64) :: send_left, send_right, local_sum, global_sum
    real(real64) :: payload, incoming

    call MPI_Init(ierr)
    call MPI_Comm_rank(MPI_COMM_WORLD, dom%rank, ierr)
    call MPI_Comm_size(MPI_COMM_WORLD, dom%size, ierr)

    opt_deadlock = .false.
    opt_mismatch = .false.
    opt_nan = .false.

    nargs = command_argument_count()
    do i = 1, nargs
        call get_command_argument(i, arg)
        if (trim(arg) == '--deadlock') opt_deadlock = .true.
        if (trim(arg) == '--mismatch') opt_mismatch = .true.
        if (trim(arg) == '--nan') opt_nan = .true.
    end do

    dom%left_rank = mod(dom%rank - 1 + dom%size, dom%size)
    dom%right_rank = mod(dom%rank + 1, dom%size)
    dom%left_ghost = 0.0_real64
    dom%right_ghost = 0.0_real64

    do i = 1, 8
        dom%local_cells(i) = real(dom%rank + 1, real64) * 10.0_real64 + real(i - 1, real64)
    end do

    ! Asymmetric heap allocation per rank for heap imbalance inspection
    allocate(rank_heap((dom%size - dom%rank) * 4096))
    rank_heap = real(dom%rank, real64) + 0.5_real64

    ! CHECKPOINT: hpc_fortran_mpi_init
    call MPI_Barrier(MPI_COMM_WORLD, ierr)

    if (opt_deadlock .and. dom%size >= 2) then
        payload = real(dom%rank, real64)
        incoming = 0.0_real64
        call MPI_Ssend(payload, 1, MPI_DOUBLE_PRECISION, dom%right_rank, 77, MPI_COMM_WORLD, ierr)
        call MPI_Recv(incoming, 1, MPI_DOUBLE_PRECISION, dom%left_rank, 77, MPI_COMM_WORLD, status, ierr)
    end if

    if (opt_mismatch .and. dom%size >= 2) then
        val = dom%rank
        if (mod(dom%rank, 2) == 0) then
            call MPI_Bcast(val, 1, MPI_INTEGER, 0, MPI_COMM_WORLD, ierr)
        else
            call MPI_Barrier(MPI_COMM_WORLD, ierr)
        end if
    end if

    send_right = dom%local_cells(8)
    send_left = dom%local_cells(1)
    if (opt_nan .and. dom%rank == 1) then
        send_right = ieee_value(send_right, ieee_quiet_nan)
    end if

    call MPI_Sendrecv(send_right, 1, MPI_DOUBLE_PRECISION, dom%right_rank, 10, &
                      dom%left_ghost, 1, MPI_DOUBLE_PRECISION, dom%left_rank, 10, &
                      MPI_COMM_WORLD, status, ierr)

    call MPI_Sendrecv(send_left, 1, MPI_DOUBLE_PRECISION, dom%left_rank, 20, &
                      dom%right_ghost, 1, MPI_DOUBLE_PRECISION, dom%right_rank, 20, &
                      MPI_COMM_WORLD, status, ierr)

    local_sum = dom%left_ghost + dom%right_ghost + sum(dom%local_cells)
    call MPI_Allreduce(local_sum, global_sum, 1, MPI_DOUBLE_PRECISION, MPI_SUM, MPI_COMM_WORLD, ierr)

    ! CHECKPOINT: hpc_fortran_mpi_halo_done
    if (dom%rank == 0) then
        write(*, '(A,I0,A,F8.2,A,F8.2,A,F10.2,A,L1)') &
            'hpc_fortran_mpi_halo: ranks=', dom%size, &
            ' left_ghost=', dom%left_ghost, &
            ' right_ghost=', dom%right_ghost, &
            ' global_sum=', global_sum, &
            ' nan_flag=', ieee_is_nan(global_sum)
    end if

    deallocate(rank_heap)
    call MPI_Finalize(ierr)
end program hpc_fortran_mpi_halo
